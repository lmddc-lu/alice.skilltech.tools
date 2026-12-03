import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  OnInit,
  afterNextRender,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';

import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { ChatbotItem, ChatbotFile, ChatbotPersonaType, ChatbotStatus, ChatbotUpdate, SyncErrorCode, JobFile, JobFileErrorCode, JobPhase, JobProgress, MoodleCourseInfo } from '../../../interfaces/chatbot-i';
import {
  ChatbotService,
  ChatbotUrlSource,
} from '../../../services/chatbot/chatbot.service';
import { MoodleCoursesService } from '../../../services/courses/moodle-courses.service';
import { ChatInterfaceComponent } from '../../shared/chat-interface/chat-interface.component';
import { AddSourcesModalComponent } from '../../shared/components/add-sources-modal/add-sources-modal.component';
import { QrCodeModalComponent } from '../../shared/components/qr-code-modal/qr-code-modal.component';
import { MoodleContentBrowserComponent } from '../../shared/components/moodle-content-browser/moodle-content-browser.component';
import { FileContentBrowserComponent } from '../../shared/components/file-content-browser/file-content-browser.component';
import { UrlContentBrowserComponent } from '../../shared/components/url-content-browser/url-content-browser.component';
import { ChatbotAppearanceComponent } from './chatbot-appearance/chatbot-appearance.component';
import { ChatbotSettingsComponent } from './chatbot-settings/chatbot-settings.component';
import { ContentSourcesComponent } from './content-sources/content-sources.component';
import {
  PendingReindex,
  ReindexConfirmDialogComponent,
} from '../../shared/components/reindex-confirm-dialog/reindex-confirm-dialog.component';
import { ConfirmDialogComponent } from '../../shared/components/confirm-dialog/confirm-dialog.component';
import { MlangPipe } from '../../../core/mlang.pipe';
import { PluralKeyPipe } from '../../../core/plural-key.pipe';
import {
  MAX_PROMPT_SUGGESTIONS,
  OPENING_QUESTION_MAX_CHARS,
  PERSONA_MAX_CHARS,
} from '../../../core/chat-limits';
import { jobFileErrorKey } from '../../../core/job-file-error';
import { personaAvatarUrl } from '../../../core/persona-avatar';
import { nowSignal } from '../../../core/clock';
import { secondsSince } from '../sessions/session-format';
import {
  countJobFiles,
  currentJobFile,
  durationLabel,
  sortJobFilesForDisplay,
} from './job-progress';
import {
  INTERFACE_LANGUAGES,
  LocalizedSuggestions,
  LocalizedText,
  compactSuggestions,
  compactText,
  injectInterfaceLanguage,
  sameInEveryLanguage,
  setInLanguages,
} from '../../../core/interface-language';
import { LanguageTabsComponent } from '../../shared/components/language-tabs/language-tabs.component';

interface PersonaCard {
  id: ChatbotPersonaType;
  titleKey: string;
  descriptionKey: string;
  avatar: string;
}

@Component({
  selector: 'app-edit-chatbot',
  imports: [
    FormsModule,
    TranslatePipe,
    ChatInterfaceComponent,
    AddSourcesModalComponent,
    ContentSourcesComponent,
    QrCodeModalComponent,
    MoodleContentBrowserComponent,
    FileContentBrowserComponent,
    UrlContentBrowserComponent,
    ChatbotAppearanceComponent,
    ChatbotSettingsComponent,
    ReindexConfirmDialogComponent,
    ConfirmDialogComponent,
    MlangPipe,
    PluralKeyPipe,
    RouterLink,
    LanguageTabsComponent,
],
  templateUrl: './edit-chatbot.component.html',
  styleUrl: './edit-chatbot.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class EditChatbotComponent implements OnInit {
  readonly personaMaxChars = PERSONA_MAX_CHARS;
  readonly maxPromptSuggestions = MAX_PROMPT_SUGGESTIONS;
  readonly openingQuestionMaxChars = OPENING_QUESTION_MAX_CHARS;

  private route = inject(ActivatedRoute);
  private injector = inject(Injector);
  private customPersonaInput =
    viewChild<ElementRef<HTMLTextAreaElement>>('customPersonaInput');
  // The sticky header grows with the sync progress block: its height places
  // the side menu and the section scroll offset below it.
  private editHeader = viewChild<ElementRef<HTMLElement>>('editHeader');
  editHeaderHeight = signal(0);
  private destroyRef = inject(DestroyRef);
  private clearSavedTimer = this.destroyRef.onDestroy(() =>
    clearTimeout(this.justSavedTimer)
  );

  // Left-hand table of contents: one entry per section, in page order.
  readonly tocSections = [
    { id: 'section-basic', label: 'editChatbot.basicInformation', icon: 'info' },
    { id: 'section-appearance', label: 'editChatbot.appearance', icon: 'palette' },
    { id: 'content-sources', label: 'editChatbot.contentSources', icon: 'book-open' },
    { id: 'section-settings', label: 'editChatbot.settings', icon: 'settings' },
  ];
  // The section shown with the side menu (wide screen, no preview): one at a
  // time, picked in the menu. Without the menu every section shows.
  openSection = signal(this.tocSections[0].id);
  // red dot on "Content sources" in the menu, so an error isn't missed
  sourcesNeedAttention = computed(
    () => this.hasFailedFiles() || !!this.syncErrorKey()
  );

  // field whose save just succeeded: shows a short "Saved" confirmation
  justSaved = signal<
    'name' | 'description' | 'persona' | 'openingQuestion' | 'suggestions' | null
  >(null);
  private justSavedTimer?: ReturnType<typeof setTimeout>;
  private router = inject(Router);
  private chatbotService = inject(ChatbotService);
  private moodleService = inject(MoodleCoursesService);
  private translate = inject(TranslateService);

  private static readonly POLL_INTERVAL_MS = 3000;
  // refresh rate of the elapsed-time labels in the progress header
  private static readonly CLOCK_TICK_MS = 1000;

  chatbot = signal<ChatbotItem | null>(null);
  loading = signal(false);
  error = signal<string | null>(null);
  showQRModal = signal(false);

  constructor() {
    effect((onCleanup) => {
      if (!this.isProcessing()) return;
      const chatbotId = this.chatbot()?.id;
      if (!chatbotId) return;

      const id = setInterval(
        () => this.pollStatus(chatbotId),
        EditChatbotComponent.POLL_INTERVAL_MS
      );
      onCleanup(() => clearInterval(id));
    });

    effect((onCleanup) => {
      const header = this.editHeader()?.nativeElement;
      if (!header) return;
      const observer = new ResizeObserver(([entry]) =>
        this.editHeaderHeight.set(entry.borderBoxSize[0].blockSize)
      );
      observer.observe(header);
      onCleanup(() => observer.disconnect());
    });

    // The sources summary reads per-file states from /files and the URL
    // sources, which the job polling does not touch: re-fetch them each time
    // a file finishes so the counts follow the running sync.
    effect(() => {
      this.jobDoneCount();
      const chatbotId = untracked(() => this.chatbot()?.id);
      if (!chatbotId || !untracked(this.isProcessing)) return;
      this.loadFiles(chatbotId);
      this.sourcesRefresh.update((v) => v + 1);
    });
  }

  private pollStatus(chatbotId: string): void {
    this.chatbotService.getChatbotById(chatbotId).subscribe({
      next: (chatbot) => {
        const prevStatus = this.chatbot()?.status;
        const nextStatus = chatbot.status;

        this.chatbot.set(chatbot);

        if (
          prevStatus === ChatbotStatus.PROCESSING &&
          (nextStatus === ChatbotStatus.READY ||
            nextStatus === ChatbotStatus.ERROR)
        ) {
          this.jobProgress.set(null);
          this.jobPhase.set(null);
          this.jobFiles.set([]);
          this.jobStartedAt.set(null);
          this.filesExpanded.set(false);
          this.loadFiles(chatbotId);
          this.sourcesRefresh.update((v) => v + 1);
        }
      },
      error: (err) => console.error('Error polling chatbot status:', err),
    });

    this.chatbotService.getJobStatus(chatbotId).subscribe({
      next: (jobStatus) => {
        if (jobStatus.progress) this.jobProgress.set(jobStatus.progress);
        this.jobPhase.set(jobStatus.phase ?? null);
        this.jobFiles.set(jobStatus.files);
        this.jobStartedAt.set(jobStatus.started_at);
      },
      error: (err) => console.error('Error polling job status:', err),
    });
  }

  isEditingName = signal(false);
  isEditingDescription = signal(false);
  isEditingPersona = signal(false);

  isEditingSuggestions = signal(false);
  isEditingOpeningQuestion = signal(false);

  editNameValue = signal('');
  editDescriptionValue = signal('');
  editPersonaValue = signal('');
  // edit buffers cover every language; the tabs pick the one shown
  editSuggestionsValue = signal<LocalizedSuggestions>({});
  editOpeningQuestionValue = signal<LocalizedText>({});
  // the version of the welcome texts shown, edited and previewed
  welcomeLanguage = signal(injectInterfaceLanguage()());
  welcomeFilled = computed(() => {
    const chatbot = this.chatbot();
    if (!chatbot) return [];
    return INTERFACE_LANGUAGES.filter(
      (lang) => !!chatbot.opening_question[lang] || (chatbot.prompt_suggestions[lang]?.length ?? 0) > 0
    );
  });
  // one text for every language; set from the texts when the chatbot loads
  welcomeSameForAll = signal(true);
  welcomeUniform = computed(() => {
    const chatbot = this.chatbot();
    return !chatbot || sameInEveryLanguage(chatbot.opening_question, chatbot.prompt_suggestions);
  });
  // the languages an edit is written to
  private welcomeEditedLanguages = computed(() =>
    this.welcomeSameForAll() ? INTERFACE_LANGUAGES : [this.welcomeLanguage()]
  );
  selectedPersonaCard = signal<ChatbotPersonaType>('assistant');
  private originalPersona = signal<string>('');
  private originalPersonaCardId = signal<ChatbotPersonaType>('assistant');

  isPersonaModified = computed(() => {
    const currentCard = this.selectedPersonaCard();
    const currentValue = this.editPersonaValue();
    const originalCard = this.originalPersonaCardId();
    const originalValue = this.originalPersona();

    return currentCard !== originalCard || currentValue !== originalValue;
  });

  isSynchronising = signal(false);
  isCancelling = signal(false);
  // update of the chatbot waiting for the user to confirm it
  pendingReindex = signal<PendingReindex | null>(null);
  isDeleting = signal(false);
  // deletion waiting for the user to confirm it
  showDeleteConfirm = signal(false);
  // Recoverable errors, shown inline because the page-level `error` signal
  // is fatal (hides the UI): starting or cancelling a sync, and deleting.
  syncError = signal<string | null>(null);
  actionError = signal<string | null>(null);

  showPreview = signal(false);
  isProcessing = computed(() => this.chatbot()?.status === ChatbotStatus.PROCESSING);
  canPreview = computed(() => this.chatbot()?.status === ChatbotStatus.READY);
  jobProgress = signal<JobProgress | null>(null);
  jobPhase = signal<JobPhase | null>(null);
  jobFiles = signal<JobFile[]>([]);
  jobStartedAt = signal<string | null>(null);
  filesExpanded = signal(false);
  private now = nowSignal(EditChatbotComponent.CLOCK_TICK_MS);

  hasJobFiles = computed(() => this.jobFiles().length > 0);
  isWaitingMetadata = computed(() => this.jobPhase() === 'waiting_metadata');
  jobCounts = computed(() => countJobFiles(this.jobFiles()));
  private jobDoneCount = computed(() => this.jobCounts().done);
  displayedJobFiles = computed(() => sortJobFilesForDisplay(this.jobFiles()));
  currentFile = computed(() => currentJobFile(this.jobFiles()));
  currentFileDuration = computed(() => {
    const seconds = secondsSince(this.currentFile()?.updated_at ?? null, this.now());
    return seconds === null ? null : durationLabel(seconds);
  });
  jobDuration = computed(() => {
    const seconds = secondsSince(this.jobStartedAt(), this.now());
    return seconds === null ? null : durationLabel(seconds);
  });

  // Derived from the enriched /files endpoint (server joins the latest
  // JobFile row), so this survives API restarts without re-stitching
  // /job-status on the client.
  failedFiles = computed(() =>
    this.files().filter((f) => f.ingestion_state === 'failed')
  );
  hasFailedFiles = computed(() => this.failedFiles().length > 0);

  // Translation key per sync-error code stored in last_sync_error.
  private readonly syncErrorKeys: Record<SyncErrorCode, string> = {
    stalled: 'editChatbot.syncError.stalled',
    cancelled: 'editChatbot.syncError.cancelled',
    failed: 'editChatbot.syncError.failed',
    partial_failure: 'editChatbot.syncError.partialFailure',
    moodle_download_denied: 'editChatbot.syncError.moodleDownloadDenied',
  };

  // Populated only on a failed sync; surfaced inline so the owner can act on
  // the cause without needing an admin to open the job detail. Maps the stored
  // code to a translation key so the message is localized and user-friendly.
  syncErrorKey = computed(() => {
    const cb = this.chatbot();
    if (cb?.status !== ChatbotStatus.ERROR || !cb.last_sync_error) {
      return null;
    }
    return this.syncErrorKeys[cb.last_sync_error];
  });

  toggleFilesExpanded(): void {
    this.filesExpanded.update((v) => !v);
  }

  // failed files are sorted first, so opening the list shows them
  showJobFiles(): void {
    this.filesExpanded.set(true);
  }

  jobFileErrorText(
    errorCode: JobFileErrorCode | null,
    errorMessage: string
  ): string {
    const errorKey = jobFileErrorKey(errorCode);
    return errorKey ? this.translate.instant(errorKey) : errorMessage;
  }

  files = signal<ChatbotFile[]>([]);
  linkedCourses = signal<MoodleCourseInfo[]>([]);

  showMoodleContentBrowser = signal(false);
  showFileContentBrowser = signal(false);
  showUrlContentBrowser = signal(false);
  // the pages to browse, handed over by the content-sources section
  browsedUrls = signal<ChatbotUrlSource[]>([]);

  // Add-sources picker state; the refresh counter tells the content-sources
  // section to re-fetch the links after a change.
  showAddSources = signal(false);
  sourcesRefresh = signal(0);

  personaCards = signal<PersonaCard[]>([
    {
      id: 'assistant',
      titleKey: 'editChatbot.personaAssistant',
      descriptionKey: 'editChatbot.personaAssistantDescription',
      avatar: personaAvatarUrl('assistant'),
    },
    {
      id: 'teacher',
      titleKey: 'editChatbot.personaTeacher',
      descriptionKey: 'editChatbot.personaTeacherDescription',
      avatar: personaAvatarUrl('teacher'),
    },
    {
      id: 'studycompanion',
      titleKey: 'editChatbot.personaStudyCompanion',
      descriptionKey: 'editChatbot.personaStudyCompanionDescription',
      avatar: personaAvatarUrl('studycompanion'),
    },
    {
      id: 'custom',
      titleKey: 'editChatbot.personaCustom',
      descriptionKey: 'editChatbot.personaCustomDescription',
      avatar: personaAvatarUrl('custom'),
    },
  ]);

  statusConfig = computed(() => {
    const status = this.chatbot()?.status;
    switch (status) {
      case ChatbotStatus.READY:
        return { label: 'editChatbot.statusReady', class: 'status-ready', icon: 'check-circle2' };
      case ChatbotStatus.PROCESSING:
        return {
          label: 'editChatbot.statusProcessing',
          class: 'status-syncing',
          icon: 'refresh',
        };
      case ChatbotStatus.ERROR:
      default:
        return { label: 'editChatbot.statusError', class: 'status-error', icon: 'x-circle' };
    }
  });

  handleMoodleContentBrowserClose(): void {
    this.showMoodleContentBrowser.set(false);
  }

  handleFileContentBrowserClose(): void {
    this.showFileContentBrowser.set(false);
  }

  openUrlContentBrowser(urls: ChatbotUrlSource[]): void {
    this.browsedUrls.set(urls);
    this.showUrlContentBrowser.set(true);
  }

  handleUrlContentBrowserClose(): void {
    this.showUrlContentBrowser.set(false);
  }

  openAddSources(): void {
    this.showAddSources.set(true);
  }

  handleSourcesSaved(): void {
    this.showAddSources.set(false);
    this.refreshSources();
  }

  private refreshSources(): void {
    const chatbot = this.chatbot();
    if (chatbot) {
      this.loadChatbot(chatbot.id);
    }
    this.sourcesRefresh.update((v) => v + 1);
  }

  handleChatbotChange(updatedChatbot: ChatbotItem): void {
    this.chatbot.set(updatedChatbot);
  }

  // Just created by the wizard: a message says what to do next. The flag
  // leaves the URL at once so a reload does not show it again.
  justCreated = signal(false);

  ngOnInit(): void {
    if (this.route.snapshot.queryParamMap.get('created')) {
      this.justCreated.set(true);
      this.router.navigate([], {
        relativeTo: this.route,
        queryParams: { created: null },
        queryParamsHandling: 'merge',
        fragment: this.route.snapshot.fragment ?? undefined,
        replaceUrl: true,
      });
    }
    const id = this.route.snapshot.paramMap.get('id');
    if (id) {
      this.loadChatbot(id);
    } else {
      this.error.set('No chatbot ID provided');
    }
  }

  private loadChatbot(id: string): void {
    this.loading.set(true);
    this.error.set(null);

    this.chatbotService.getChatbotById(id).subscribe({
      next: (chatbot) => {
        this.chatbot.set(chatbot);
        this.initializeEditValues(chatbot);
        if (this.route.snapshot.fragment === 'sources') {
          this.openSection.set('content-sources');
          afterNextRender(() => this.revealContentSources(), {
            injector: this.injector,
          });
        }
        this.loading.set(false);
        if (chatbot.status === ChatbotStatus.PROCESSING) {
          // Polling fires every 3s via the constructor effect; kick one
          // immediate fetch so the progress bar paints on initial load.
          this.fetchJobStatusOnce(id);
        }
        this.loadFiles(id);
        this.loadMoodleCourses(id, chatbot.datasource_types);
      },
      error: (err) => {
        console.error('Error loading chatbot:', err);
        this.error.set('Failed to load chatbot');
        this.loading.set(false);
      },
    });
  }

  // Side menu click: shows that section, from its top.
  selectSection(event: Event, id: string): void {
    event.preventDefault();
    this.openSection.set(id);
    // every section starts at the same place under the header: back to the
    // top of the panel (scrolling to the section would push a long one, like
    // Settings, further down than the others)
    afterNextRender(
      () => document.querySelector('.edit-panel')?.scrollTo({ top: 0 }),
      { injector: this.injector }
    );
  }

  // Reached from a chatbot card's file count: scroll to the content sources
  // and flash them once.
  private revealContentSources(): void {
    const section = document.getElementById('content-sources');
    if (!section) return;
    const reduceMotion = window.matchMedia(
      '(prefers-reduced-motion: reduce)'
    ).matches;
    section.scrollIntoView({
      behavior: reduceMotion ? 'auto' : 'smooth',
      block: 'start',
    });
    section.classList.add('section-highlight');
    // other animations inside the section bubble up too; wait for ours
    const onEnd = (event: AnimationEvent) => {
      if (event.animationName !== 'section-highlight') return;
      section.classList.remove('section-highlight');
      section.removeEventListener('animationend', onEnd);
    };
    section.addEventListener('animationend', onEnd);
  }

  private loadFiles(chatbotId: string): void {
    this.chatbotService.listFiles(chatbotId).subscribe({
      next: (res) => this.files.set(res.files),
      error: (err) => console.error('Error loading files:', err),
    });
  }

  private fetchJobStatusOnce(chatbotId: string): void {
    this.chatbotService.getJobStatus(chatbotId).subscribe({
      next: (jobStatus) => {
        if (jobStatus.progress) {
          this.jobProgress.set(jobStatus.progress);
        }
        this.jobPhase.set(jobStatus.phase ?? null);
        this.jobFiles.set(jobStatus.files);
        this.jobStartedAt.set(jobStatus.started_at);
      },
      error: (err) => console.error('Error fetching job status:', err),
    });
  }

  private loadMoodleCourses(chatbotId: string, datasourceTypes: string[]): void {
    if (!datasourceTypes.includes('MOODLE')) return;
    this.moodleService.getMoodleCourses(chatbotId).subscribe({
      next: (res) => this.linkedCourses.set(res.linked_courses),
      error: (err) => console.error('Error loading moodle courses:', err),
    });
  }

  private initializeEditValues(chatbot: ChatbotItem): void {
    this.editNameValue.set(chatbot.name);
    this.editDescriptionValue.set(chatbot.description || '');
    this.editPersonaValue.set(chatbot.custom_persona ?? '');
    this.editSuggestionsValue.set(chatbot.prompt_suggestions);
    this.editOpeningQuestionValue.set(chatbot.opening_question);
    this.welcomeSameForAll.set(sameInEveryLanguage(chatbot.opening_question, chatbot.prompt_suggestions));

    this.originalPersona.set(chatbot.custom_persona ?? '');

    this.selectedPersonaCard.set(chatbot.persona_type);
    this.originalPersonaCardId.set(chatbot.persona_type);
  }

  startEditingName(): void {
    this.isEditingName.set(true);
    this.editNameValue.set(this.chatbot()?.name || '');
  }

  // Shows the "Saved" confirmation next to a field for two seconds.
  private flashSaved(field: NonNullable<ReturnType<typeof this.justSaved>>): void {
    clearTimeout(this.justSavedTimer);
    this.justSaved.set(field);
    this.justSavedTimer = setTimeout(() => this.justSaved.set(null), 2000);
  }

  saveName(): void {
    const newName = this.editNameValue().trim();
    const chatbot = this.chatbot();

    if (newName && chatbot) {
      this.chatbotService
        .updateChatbot(chatbot.id, { name: newName })
        .subscribe({
          next: (updatedChatbot) => {
            this.chatbot.set(updatedChatbot);
            this.isEditingName.set(false);
            this.flashSaved('name');
          },
          error: (err) => {
            console.error('Error updating name:', err);
          },
        });
    }
  }

  cancelEditName(): void {
    this.editNameValue.set(this.chatbot()?.name || '');
    this.isEditingName.set(false);
  }

  startEditingDescription(): void {
    this.isEditingDescription.set(true);
    this.editDescriptionValue.set(this.chatbot()?.description || '');
  }

  saveDescription(): void {
    const newDescription = this.editDescriptionValue().trim();
    const chatbot = this.chatbot();

    if (chatbot) {
      this.chatbotService
        .updateChatbot(chatbot.id, { description: newDescription })
        .subscribe({
          next: (updatedChatbot) => {
            this.chatbot.set(updatedChatbot);
            this.isEditingDescription.set(false);
            this.flashSaved('description');
          },
          error: (err) => {
            console.error('Error updating description:', err);
          },
        });
    }
  }

  cancelEditDescription(): void {
    this.editDescriptionValue.set(this.chatbot()?.description || '');
    this.isEditingDescription.set(false);
  }

  selectPersonaCard(cardId: ChatbotPersonaType): void {
    this.selectedPersonaCard.set(cardId);
    if (cardId !== 'custom') {
      // a preset has nothing more to fill in: save it right away, dropping
      // any unsaved edit of the custom prompt (the stored one is kept)
      this.editPersonaValue.set(this.originalPersona());
      if (cardId !== this.originalPersonaCardId()) this.savePersona();
      return;
    }
    // the textarea only renders once "custom" is selected: focus it then,
    // caret at the end of the stored prompt
    afterNextRender(
      () => {
        const textarea = this.customPersonaInput()?.nativeElement;
        if (!textarea) return;
        textarea.focus();
        textarea.setSelectionRange(textarea.value.length, textarea.value.length);
      },
      { injector: this.injector }
    );
  }

  startEditingPersona(): void {
    this.isEditingPersona.set(true);
  }

  savePersona(): void {
    const newPersonaType = this.selectedPersonaCard();
    const chatbot = this.chatbot();

    // A preset keeps the stored custom prompt, so switching back to custom
    // restores it.
    const update: ChatbotUpdate =
      newPersonaType === 'custom'
        ? {
            persona_type: newPersonaType,
            custom_persona: this.editPersonaValue().trim(),
          }
        : { persona_type: newPersonaType };

    if (chatbot) {
      this.chatbotService
        .updateChatbot(chatbot.id, update)
        .subscribe({
          next: (updatedChatbot) => {
            this.chatbot.set(updatedChatbot);
            this.editPersonaValue.set(updatedChatbot.custom_persona ?? '');
            this.originalPersona.set(updatedChatbot.custom_persona ?? '');
            this.originalPersonaCardId.set(updatedChatbot.persona_type);
            this.isEditingPersona.set(false);
            this.flashSaved('persona');
          },
          error: (err) => {
            console.error('Error updating persona:', err);
          },
        });
    }
  }

  cancelEditPersona(): void {
    this.editPersonaValue.set(this.originalPersona());
    this.selectedPersonaCard.set(this.originalPersonaCardId());
    this.isEditingPersona.set(false);
  }

  startEditingOpeningQuestion(): void {
    this.isEditingOpeningQuestion.set(true);
    this.editOpeningQuestionValue.set({ ...(this.chatbot()?.opening_question ?? {}) });
  }

  updateOpeningQuestion(value: string): void {
    this.editOpeningQuestionValue.set(
      setInLanguages(this.editOpeningQuestionValue(), this.welcomeEditedLanguages(), value)
    );
  }

  saveOpeningQuestion(): void {
    const chatbot = this.chatbot();
    if (!chatbot) return;

    this.chatbotService
      .updateChatbot(chatbot.id, {
        opening_question: compactText(this.editOpeningQuestionValue()),
      })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbot.set(updatedChatbot);
          this.isEditingOpeningQuestion.set(false);
          this.flashSaved('openingQuestion');
        },
        error: (err) => {
          console.error('Error updating opening question:', err);
        },
      });
  }

  cancelEditOpeningQuestion(): void {
    this.editOpeningQuestionValue.set(this.chatbot()?.opening_question ?? {});
    this.isEditingOpeningQuestion.set(false);
  }

  startEditingSuggestions(): void {
    this.isEditingSuggestions.set(true);
    this.editSuggestionsValue.set({ ...(this.chatbot()?.prompt_suggestions ?? {}) });
  }

  startEditingSuggestionsWithNew(): void {
    this.startEditingSuggestions();
    this.addSuggestion();
  }

  private editedSuggestions(): string[] {
    return this.editSuggestionsValue()[this.welcomeLanguage()] ?? [];
  }

  private setEditedSuggestions(list: string[]): void {
    this.editSuggestionsValue.set(setInLanguages(this.editSuggestionsValue(), this.welcomeEditedLanguages(), list));
  }

  addSuggestion(): void {
    const current = this.editedSuggestions();
    if (current.length < MAX_PROMPT_SUGGESTIONS) {
      this.setEditedSuggestions([...current, '']);
    }
  }

  removeSuggestion(index: number): void {
    this.setEditedSuggestions(this.editedSuggestions().filter((_, i) => i !== index));
  }

  updateSuggestion(index: number, value: string): void {
    this.setEditedSuggestions(this.editedSuggestions().map((s, i) => (i === index ? value : s)));
  }

  saveSuggestions(): void {
    const chatbot = this.chatbot();
    if (!chatbot) return;

    const suggestions = compactSuggestions(this.editSuggestionsValue());

    this.chatbotService
      .updateChatbot(chatbot.id, { prompt_suggestions: suggestions })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbot.set(updatedChatbot);
          this.editSuggestionsValue.set(updatedChatbot.prompt_suggestions);
          this.isEditingSuggestions.set(false);
          this.flashSaved('suggestions');
        },
        error: (err) => {
          console.error('Error updating prompt suggestions:', err);
        },
      });
  }

  cancelEditSuggestions(): void {
    this.editSuggestionsValue.set(this.chatbot()?.prompt_suggestions ?? {});
    this.isEditingSuggestions.set(false);
  }

  // One text for every language saves the selected language's texts to all
  // of them; texts already the same everywhere need no save.
  setWelcomeSameForAll(sameForAll: boolean): void {
    const chatbot = this.chatbot();
    if (!chatbot) return;
    if (!sameForAll || this.welcomeUniform()) {
      this.welcomeSameForAll.set(sameForAll);
      return;
    }
    const lang = this.welcomeLanguage();
    this.chatbotService
      .updateChatbot(chatbot.id, {
        opening_question: compactText(setInLanguages({}, INTERFACE_LANGUAGES, chatbot.opening_question[lang] ?? '')),
        prompt_suggestions: compactSuggestions(
          setInLanguages({}, INTERFACE_LANGUAGES, chatbot.prompt_suggestions[lang] ?? [])
        ),
      })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbot.set(updatedChatbot);
          this.editOpeningQuestionValue.set(updatedChatbot.opening_question);
          this.editSuggestionsValue.set(updatedChatbot.prompt_suggestions);
          this.welcomeSameForAll.set(true);
        },
        error: (err) => {
          console.error('Error applying one welcome text to every language:', err);
        },
      });
  }

  toggleCiteSources(citeSources: boolean): void {
    const chatbot = this.chatbot();
    if (!chatbot) return;

    this.chatbotService
      .updateChatbot(chatbot.id, { cite_sources: citeSources })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbot.set(updatedChatbot);
        },
        error: (err) => {
          console.error('Error updating cite_sources:', err);
        },
      });
  }

  // The OCR setting only applies when the files are read again, so with
  // linked sources the change also starts an update, after confirmation.
  toggleForceOcr(forceOcr: boolean): void {
    const chatbot = this.chatbot();
    if (!chatbot) return;

    if (chatbot.datasource_types.length === 0) {
      this.saveForceOcr(chatbot.id, forceOcr, () => undefined);
      return;
    }
    this.pendingReindex.set({
      chatbotNames: [chatbot.name],
      run: () =>
        this.saveForceOcr(chatbot.id, forceOcr, () => this.synchronizeChatbot()),
    });
  }

  private saveForceOcr(
    chatbotId: string,
    forceOcr: boolean,
    onSaved: () => void
  ): void {
    this.syncError.set(null);
    this.chatbotService
      .updateChatbot(chatbotId, { force_ocr: forceOcr })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbot.set(updatedChatbot);
          onSaved();
        },
        error: (err) => {
          console.error('Error updating force_ocr:', err);
          this.syncError.set('editChatbot.forceOcrSaveFailed');
        },
      });
  }

  confirmSynchronize(): void {
    const chatbot = this.chatbot();
    if (!chatbot) return;
    this.pendingReindex.set({
      chatbotNames: [chatbot.name],
      run: () => this.synchronizeChatbot(),
    });
  }

  runPendingReindex(pending: PendingReindex): void {
    this.pendingReindex.set(null);
    pending.run();
  }

  synchronizeChatbot(): void {
    const chatbot = this.chatbot();
    if (!chatbot || this.isSynchronising()) return;

    this.isSynchronising.set(true);
    this.showPreview.set(false);
    this.syncError.set(null);

    this.chatbotService.synchronizeChatbot(chatbot.id).subscribe({
      next: (syncingChatbot) => {
        this.chatbot.set(syncingChatbot);
        this.isSynchronising.set(false);
      },
      error: (err) => {
        console.error('Error synchronizing chatbot:', err);
        this.syncError.set('editChatbot.syncFailed');
        this.isSynchronising.set(false);
      },
    });
  }

  cancelIndexing(): void {
    const chatbot = this.chatbot();
    if (!chatbot || this.isCancelling()) return;

    this.isCancelling.set(true);
    this.syncError.set(null);

    this.chatbotService.cancelIndexing(chatbot.id).subscribe({
      next: (cancelledChatbot) => {
        this.jobProgress.set(null);
        this.jobPhase.set(null);
        this.jobFiles.set([]);
        this.jobStartedAt.set(null);
        this.chatbot.set(cancelledChatbot);
        this.isCancelling.set(false);
      },
      error: (err) => {
        console.error('Error cancelling indexing:', err);
        this.syncError.set('editChatbot.cancelFailed');
        this.isCancelling.set(false);
      },
    });
  }

  previewChatbot(): void {
    this.showPreview.update((show) => !show);
  }

  confirmDelete(): void {
    if (!this.chatbot() || this.isDeleting()) return;
    this.showDeleteConfirm.set(true);
  }

  deleteChatbot(): void {
    this.showDeleteConfirm.set(false);
    const chatbot = this.chatbot();
    if (!chatbot || this.isDeleting()) return;

    this.isDeleting.set(true);
    this.actionError.set(null);

    this.chatbotService.deleteChatbot(chatbot.id).subscribe({
      next: () => {
        this.isDeleting.set(false);
        this.router.navigate(['/chatbots']);
      },
      error: (err) => {
        console.error('Error deleting chatbot:', err);
        this.actionError.set('editChatbot.deleteFailed');
        this.isDeleting.set(false);
      },
    });
  }

  goBack(): void {
    this.router.navigate(['/chatbots']);
  }
}
