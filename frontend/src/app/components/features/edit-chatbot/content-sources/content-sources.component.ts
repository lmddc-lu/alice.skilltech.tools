import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
} from '@angular/core';

import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { forkJoin } from 'rxjs';
import { jobFileErrorKey } from '../../../../core/job-file-error';
import {
  ChatbotFile,
  JobFile,
  ReindexSchedule,
  SyncErrorCode,
} from '../../../../interfaces/chatbot-i';
import { MoodleConnection } from '../../../../interfaces/library-i';
import {
  ChatbotMoodleSourceLink,
  ChatbotService,
  ChatbotUrlPage,
  ChatbotUrlSource,
} from '../../../../services/chatbot/chatbot.service';
import { LibraryService } from '../../../../services/library/library.service';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';
import { MlangPipe } from '../../../../core/mlang.pipe';
import { PluralKeyPipe } from '../../../../core/plural-key.pipe';
import { DAYS_OF_WEEK } from '../chatbot-settings/chatbot-settings.component';

// names listed under a group before "+n"
const PREVIEW_NAMES = 3;

// Every file_id the sync worker gives a Moodle file, activity, section or
// glossary entry starts with this (sync/worker/src/core/moodle_adapter.py).
// Moodle items have no row in the API, so their state is only on the job.
const MOODLE_FILE_ID_PREFIX = 'moodle_';

// A Moodle connection linked to the chatbot, with its course selection.
interface LinkedMoodleConnection {
  connection: MoodleConnection;
  selectedCourseCount: number;
}

// How many linked files sit in each ingestion state.
interface IngestionStateCounts {
  ingested: number;
  pending: number;
  failed: number;
}

// Summary of the sources linked to a chatbot, grouped by type, with the date
// of the content the chatbot answers with and the button that updates it.
// Linking and unlinking happens in the "Manage sources" picker opened by the
// parent, which also runs the update and its cancellation.
@Component({
  selector: 'app-content-sources',
  imports: [TranslatePipe, LocalizedDatePipe, MlangPipe, PluralKeyPipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './content-sources.component.html',
  styleUrl: './content-sources.component.scss',
})
export class ContentSourcesComponent {
  private chatbotService = inject(ChatbotService);
  private libraryService = inject(LibraryService);
  private translate = inject(TranslateService);

  chatbotId = input.required<string>();
  files = input.required<ChatbotFile[]>();
  forceOcr = input.required<boolean>();
  disabled = input.required<boolean>();
  // Bumped by the parent after the picker saves, to re-fetch the links.
  refreshToken = input.required<number>();
  // when the chatbot's last sync completed; null until one does
  lastSync = input.required<string | null>();
  schedule = input.required<ReindexSchedule>();
  // a sync is running
  processing = input.required<boolean>();
  // the request starting a sync is on its way
  synchronising = input.required<boolean>();
  cancelling = input.required<boolean>();
  // translation key of a sync that could not start or be cancelled
  syncError = input.required<string | null>();
  // outcome of the last sync, null when it went through
  lastSyncError = input.required<SyncErrorCode | null>();
  indexUpgradeAvailable = input.required<boolean>();

  // drawer state, owned by the editor (one section open at a time); not

  manageSources = output<void>();
  browseFiles = output<void>();
  browseMoodle = output<void>();
  browseUrls = output<ChatbotUrlSource[]>();
  forceOcrChange = output<boolean>();
  synchronize = output<void>();
  cancelSync = output<void>();

  loadingSources = signal(false);
  sourcesError = signal<string | null>(null);

  private moodleLinks = signal<ChatbotMoodleSourceLink[]>([]);
  private connections = signal<MoodleConnection[]>([]);

  linkedUrls = signal<ChatbotUrlSource[]>([]);

  // Moodle items of the latest sync, with their state in it
  private moodleJobFiles = signal<JobFile[]>([]);
  failedMoodleFiles = computed(() =>
    this.moodleJobFiles().filter((file) => file.state === 'failed')
  );

  regularFiles = computed(() => this.files().filter((f) => !f.is_free_text));
  textEntries = computed(() => this.files().filter((f) => f.is_free_text));
  failedFiles = computed(() =>
    this.files().filter((f) => f.ingestion_state === 'failed')
  );

  regularFilesSize = computed(() =>
    this.regularFiles().reduce((sum, file) => sum + file.size, 0)
  );

  regularFileStates = computed(() => countStates(this.regularFiles()));
  textEntryStates = computed(() => countStates(this.textEntries()));
  // a fetch failure without earlier pages has nothing to ingest, so the
  // states count the fetched pages and the failures list both kinds
  urlStates = computed(() =>
    countStates(this.linkedUrls().flatMap((entry) => entry.pages))
  );

  failedUrls = computed<UrlFailureRow[]>(() =>
    this.linkedUrls().flatMap((entry) => {
      const rows: UrlFailureRow[] = [];
      if (entry.fetch_status === 'failed') {
        rows.push({
          id: entry.id,
          name: entry.title || entry.display_name,
          url: entry.url,
          text: this.translate.instant(
            `library.urlFailure.${entry.failure_reason ?? 'fetch_failed'}`
          ),
        });
      }
      for (const page of entry.pages) {
        if (page.ingestion_state === 'failed') {
          rows.push({
            id: page.id,
            name: page.title || page.url,
            url: page.url,
            text: this.urlPageErrorText(page),
          });
        }
      }
      return rows;
    })
  );

  linkedConnections = computed<LinkedMoodleConnection[]>(() => {
    const byId = new Map(this.connections().map((c) => [c.id, c]));
    return this.moodleLinks()
      .map((link) => {
        const connection = byId.get(link.datasource_id);
        if (!connection) return null;
        return {
          connection,
          selectedCourseCount: link.course_ids.length,
        };
      })
      .filter((entry): entry is LinkedMoodleConnection => entry !== null);
  });

  // names shown under each group, so the sources are visible without opening the picker
  fileNames = computed(() => this.regularFiles().map((f) => f.filename));
  textNames = computed(() => this.textEntries().map((f) => f.filename));
  moodleNames = computed(() =>
    this.linkedConnections().map((entry) => entry.connection.name)
  );
  urlNames = computed(() =>
    this.linkedUrls().map((entry) => entry.title || entry.display_name)
  );

  selectedCourseCount = computed(() =>
    this.linkedConnections().reduce(
      (sum, entry) => sum + entry.selectedCourseCount,
      0
    )
  );

  // Moodle courses and web pages only reach the chatbot through a sync;
  // files and texts are indexed as soon as they are linked or edited
  hasDynamicSources = computed(
    () => this.linkedConnections().length > 0 || this.linkedUrls().length > 0
  );

  // Why an update would do something for files and texts, which are
  // otherwise indexed as soon as they are linked or edited.
  updateReasons = computed<string[]>(() => {
    const lastError = this.lastSyncError();
    const reasons: string[] = [];
    if (this.indexUpgradeAvailable()) {
      reasons.push('editChatbot.updateReason.rebuild');
    }
    if (lastError !== null && lastError !== 'partial_failure') {
      reasons.push('editChatbot.updateReason.lastFailed');
    }
    if (this.failedFiles().length > 0 || lastError === 'partial_failure') {
      reasons.push('editChatbot.updateReason.failedFiles');
    }
    return reasons;
  });

  // The update box shows when an update would do something, while one runs
  // since it holds the cancel button, and when one could not start.
  showFreshness = computed(
    () =>
      this.processing() ||
      this.hasDynamicSources() ||
      this.updateReasons().length > 0 ||
      this.syncError() !== null
  );

  scheduleDayKey = computed(
    () =>
      DAYS_OF_WEEK.find((day) => day.value === this.schedule().day_of_week)
        ?.labelKey ?? ''
  );

  // HH:mm of the scheduled run, in the scheduler timezone (SCHEDULER_TIMEZONE,
  // Europe/Luxembourg by default) like the settings
  scheduleTime = computed(() => {
    const { hour, minute } = this.schedule();
    return `${String(hour ?? 0).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
  });

  hasSources = computed(
    () =>
      this.files().length > 0 ||
      this.linkedConnections().length > 0 ||
      this.linkedUrls().length > 0
  );

  constructor() {
    effect(() => {
      this.refreshToken();
      this.loadSources(this.chatbotId());
    });
  }

  private loadSources(chatbotId: string): void {
    this.loadingSources.set(true);
    this.sourcesError.set(null);

    forkJoin({
      sources: this.chatbotService.getSources(chatbotId),
      urls: this.chatbotService.getUrlSources(chatbotId),
      connections: this.libraryService.listMoodleConnections(),
      job: this.chatbotService.getJobStatus(chatbotId),
    }).subscribe({
      next: ({ sources, urls, connections, job }) => {
        this.moodleLinks.set(sources.moodle);
        this.linkedUrls.set(urls.urls);
        this.connections.set(connections.connections);
        this.moodleJobFiles.set(
          job.files.filter((file) =>
            file.external_file_id.startsWith(MOODLE_FILE_ID_PREFIX)
          )
        );
        this.loadingSources.set(false);
      },
      error: (err) => {
        console.error('Error loading chatbot sources:', err);
        this.sourcesError.set(
          this.translate.instant('editChatbot.loadSourcesError')
        );
        this.loadingSources.set(false);
      },
    });
  }

  // The checkbox follows the saved setting: it changes once the parent has
  // applied the new value, which can wait for the user to confirm.
  onForceOcrToggle(checkbox: HTMLInputElement): void {
    const requested = checkbox.checked;
    checkbox.checked = this.forceOcr();
    this.forceOcrChange.emit(requested);
  }

  fileErrorText(file: ChatbotFile): string {
    return this.ingestionErrorText(
      file.ingestion_error_code,
      file.ingestion_error
    );
  }

  moodleFileErrorText(file: JobFile): string {
    return this.ingestionErrorText(file.error_code, file.error_message);
  }

  private urlPageErrorText(page: ChatbotUrlPage): string {
    return this.ingestionErrorText(
      page.ingestion_error_code,
      page.ingestion_error
    );
  }

  private ingestionErrorText(
    errorCode: string | null | undefined,
    errorMessage: string | null | undefined
  ): string {
    const errorKey = jobFileErrorKey(errorCode);
    if (errorKey) {
      return this.translate.instant(errorKey);
    }
    return (
      errorMessage ?? this.translate.instant('editChatbot.ingestionFailed')
    );
  }

  // The first names, and how many more there are.
  namesPreview(names: string[]): string {
    const shown = names.slice(0, PREVIEW_NAMES).join(', ');
    const more = names.length - PREVIEW_NAMES;
    return more > 0 ? `${shown} +${more}` : shown;
  }

  formatFileSize(bytes: number): string {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return Math.round((bytes / Math.pow(k, i)) * 100) / 100 + ' ' + sizes[i];
  }
}

// Skipped items were unchanged since the last sync, so their content is
// already indexed. Items without an ingestion state have not been processed yet.
interface UrlFailureRow {
  id: string;
  name: string;
  url: string;
  text: string;
}

function countStates(
  items: { ingestion_state: string | null }[]
): IngestionStateCounts {
  return items.reduce<IngestionStateCounts>(
    (counts, item) => {
      switch (item.ingestion_state) {
        case 'ingested':
        case 'skipped':
          return { ...counts, ingested: counts.ingested + 1 };
        case 'failed':
          return { ...counts, failed: counts.failed + 1 };
        default:
          return { ...counts, pending: counts.pending + 1 };
      }
    },
    { ingested: 0, pending: 0, failed: 0 }
  );
}
