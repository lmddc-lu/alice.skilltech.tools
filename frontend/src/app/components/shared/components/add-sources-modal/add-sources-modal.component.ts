import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { CdkTrapFocus } from '@angular/cdk/a11y';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import {
  ChatbotMoodleSourceLink,
  ChatbotService,
} from '../../../../services/chatbot/chatbot.service';
import {
  PendingReindex,
  ReindexConfirmDialogComponent,
} from '../reindex-confirm-dialog/reindex-confirm-dialog.component';
import { ConfirmDialogComponent } from '../confirm-dialog/confirm-dialog.component';
import { LibraryBrowserComponent } from '../library-browser/library-browser.component';
import { PluralKeyPipe } from '../../../../core/plural-key.pipe';
import {
  SourcePicker,
  SourceSelection,
  copySelection,
  countAdded,
  countRemoved,
  courseKey,
  courseKeyConnection,
  courseKeyCourse,
  selectionSize,
} from '../library-browser/library-selection';

// Moodle links of the API, one per connection, from "{connectionId}:{courseId}"
// course keys.
function moodleLinks(courseKeys: Set<string>): ChatbotMoodleSourceLink[] {
  const coursesByConnection = new Map<string, string[]>();
  for (const key of courseKeys) {
    const connectionId = courseKeyConnection(key);
    coursesByConnection.set(connectionId, [
      ...(coursesByConnection.get(connectionId) ?? []),
      courseKeyCourse(key),
    ]);
  }
  return Array.from(coursesByConnection.entries()).map(
    ([datasource_id, course_ids]) => ({ datasource_id, course_ids })
  );
}

// "Manage sources" dialog of a chatbot: the library in its picker form, with
// a footer summarizing what saving would link and unlink.
@Component({
  selector: 'app-add-sources-modal',
  imports: [
    CdkTrapFocus,
    TranslatePipe,
    PluralKeyPipe,
    ReindexConfirmDialogComponent,
    ConfirmDialogComponent,
    LibraryBrowserComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './add-sources-modal.component.html',
  styleUrl: './add-sources-modal.component.scss',
})
export class AddSourcesModalComponent implements OnInit {
  private chatbotService = inject(ChatbotService);
  private translate = inject(TranslateService);

  chatbotId = input.required<string>();
  chatbotName = input.required<string>();

  closed = output<void>();
  saved = output<void>();

  loading = signal(false);
  saving = signal(false);
  error = signal<string | null>(null);
  // save waiting for the user to confirm the chatbot update it starts
  pendingReindex = signal<PendingReindex | null>(null);
  // close requested with unsaved changes, waiting for the user to confirm
  showDiscardConfirm = signal(false);

  // set once the chatbot's sources are loaded
  picker = signal<SourcePicker | null>(null);
  selected = signal<SourceSelection>({
    fileIds: new Set(),
    urlIds: new Set(),
    courseKeys: new Set(),
  });

  addedCount = computed(() => {
    const picker = this.picker();
    return picker === null ? 0 : countAdded(picker.linked, this.selected());
  });

  removedCount = computed(() => {
    const picker = this.picker();
    return picker === null ? 0 : countRemoved(picker.linked, this.selected());
  });

  hasChanges = computed(() => this.addedCount() + this.removedCount() > 0);

  selectedTotal = computed(() => selectionSize(this.selected()));

  ngOnInit(): void {
    this.loading.set(true);
    this.chatbotService.getSources(this.chatbotId()).subscribe({
      next: (sources) => {
        const linked: SourceSelection = {
          fileIds: new Set(sources.file_ids),
          urlIds: new Set(sources.url_ids),
          courseKeys: new Set(
            sources.moodle.flatMap((link) =>
              link.course_ids.map((courseId) =>
                courseKey(link.datasource_id, courseId)
              )
            )
          ),
        };
        this.picker.set({ chatbotId: this.chatbotId(), linked });
        this.selected.set(copySelection(linked));
        this.loading.set(false);
      },
      error: (err) => {
        console.error('Error loading chatbot sources:', err);
        this.error.set(
          err.error?.detail || this.translate.instant('library.pickerLoadError')
        );
        this.loading.set(false);
      },
    });
  }

  onOverlayClick(event: MouseEvent): void {
    if (event.target === event.currentTarget) {
      this.requestClose();
    }
  }

  // Closes the picker, asking first when unsaved changes would be lost.
  requestClose(): void {
    if (this.hasChanges()) {
      this.showDiscardConfirm.set(true);
      return;
    }
    this.closed.emit();
  }

  runPendingReindex(pending: PendingReindex): void {
    this.pendingReindex.set(null);
    pending.run();
  }

  // Saving updates the chatbot, unless it removes every source (the index
  // is then dropped), so ask first.
  saveSelection(): void {
    if (this.saving() || !this.hasChanges()) return;
    if (this.selectedTotal() === 0) {
      this.persistSelection();
      return;
    }
    this.pendingReindex.set({
      chatbotNames: [this.chatbotName()],
      run: () => this.persistSelection(),
    });
  }

  private persistSelection(): void {
    this.saving.set(true);
    this.error.set(null);
    const selected = this.selected();

    // one request for every family: the API then starts a single sync
    this.chatbotService
      .setSources(this.chatbotId(), {
        file_ids: Array.from(selected.fileIds),
        url_ids: Array.from(selected.urlIds),
        moodle: moodleLinks(selected.courseKeys),
      })
      .subscribe({
        next: () => {
          this.saving.set(false);
          this.saved.emit();
          this.closed.emit();
        },
        error: (err) => {
          console.error('Error saving source selection:', err);
          this.error.set(
            err.error?.detail || this.translate.instant('library.pickerSaveError')
          );
          this.saving.set(false);
        },
      });
  }
}
