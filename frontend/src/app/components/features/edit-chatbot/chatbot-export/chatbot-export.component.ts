import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { nowSignal } from '../../../../core/clock';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';
import { PluralKeyPipe } from '../../../../core/plural-key.pipe';
import {
  ChatbotExportStatus,
  ChatbotService,
  ExportBlockedCourse,
} from '../../../../services/chatbot/chatbot.service';

// time left before the retention sweep deletes the archive; `soon` once the
// expiry passed, since the hourly sweep deletes it up to an hour later
export type ArchiveTimeLeft =
  | { unit: 'hours'; count: number }
  | { unit: 'minutes'; count: number }
  | { unit: 'soon' };

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;

export function archiveTimeLeft(expiresAt: string, now: number): ArchiveTimeLeft {
  const remainingMs = Date.parse(expiresAt) - now;
  if (remainingMs >= HOUR_MS) {
    return { unit: 'hours', count: Math.floor(remainingMs / HOUR_MS) };
  }
  if (remainingMs > 0) {
    return { unit: 'minutes', count: Math.max(1, Math.floor(remainingMs / MINUTE_MS)) };
  }
  return { unit: 'soon' };
}

@Component({
  selector: 'app-chatbot-export',
  imports: [TranslatePipe, LocalizedDatePipe, PluralKeyPipe],
  templateUrl: './chatbot-export.component.html',
  styleUrl: './chatbot-export.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChatbotExportComponent {
  // the chatbot editor's existing polling interval
  static readonly POLL_INTERVAL_MS = 3000;
  // refresh of the time left before the archive is deleted
  static readonly EXPIRY_TICK_MS = MINUTE_MS;

  private chatbotService = inject(ChatbotService);

  chatbotId = input.required<string>();

  latest = signal<ChatbotExportStatus | null>(null);
  blockedCourses = signal<ExportBlockedCourse[]>([]);
  isStarting = signal(false);
  // translation key of a recoverable error shown under the section
  errorKey = signal<string | null>(null);
  private now = nowSignal(ChatbotExportComponent.EXPIRY_TICK_MS);

  isRunning = computed(() => {
    const status = this.latest()?.status;
    return status === 'pending' || status === 'running';
  });

  downloadUrl = computed(() => {
    const job = this.latest();
    if (!job?.archive_available) return null;
    return this.chatbotService.exportDownloadUrl(this.chatbotId(), job.job_id);
  });

  // when the archive is deleted; null when it is not available or kept
  // with no time limit
  expiresAt = computed(() => {
    const job = this.latest();
    return job?.archive_available ? job.expires_at : null;
  });

  timeLeft = computed(() => {
    const expiresAt = this.expiresAt();
    return expiresAt ? archiveTimeLeft(expiresAt, this.now()) : null;
  });

  // why the latest export has no archive, as a translation key
  failureKey = computed(() => {
    const job = this.latest();
    if (!job) return null;
    switch (job.status) {
      case 'failed':
        return `chatbotArchive.exportError.${job.error_code ?? 'unexpected'}`;
      case 'stalled':
        return 'chatbotArchive.export.stalled';
      case 'cancelled':
        return 'chatbotArchive.export.cancelled';
      case 'completed':
        return job.archive_available
          ? null
          : 'chatbotArchive.errorCode.archive_deleted';
      default:
        return null;
    }
  });

  constructor() {
    // the latest export is shown again after a page reload
    effect(() => {
      const chatbotId = this.chatbotId();
      untracked(() => this.loadLatest(chatbotId));
    });

    effect((onCleanup) => {
      if (!this.isRunning()) return;
      const chatbotId = this.chatbotId();
      const id = setInterval(
        () => this.loadLatest(chatbotId),
        ChatbotExportComponent.POLL_INTERVAL_MS
      );
      onCleanup(() => clearInterval(id));
    });
  }

  startExport(): void {
    if (this.isStarting() || this.isRunning()) return;
    const chatbotId = this.chatbotId();
    this.isStarting.set(true);
    this.errorKey.set(null);

    this.chatbotService.startExport(chatbotId).subscribe({
      next: (result) => {
        this.isStarting.set(false);
        switch (result.kind) {
          case 'started':
          case 'alreadyRunning':
            this.blockedCourses.set([]);
            this.loadLatest(chatbotId);
            break;
          case 'coursesNeverSynced':
            this.blockedCourses.set(result.courses);
            break;
          case 'publishFailed':
            this.blockedCourses.set([]);
            this.errorKey.set('chatbotArchive.errorCode.export_publish_failed');
            this.loadLatest(chatbotId);
            break;
        }
      },
      error: (error) => {
        console.error('Error starting chatbot export:', error);
        this.isStarting.set(false);
        this.errorKey.set('chatbotArchive.export.startFailed');
      },
    });
  }

  formatFileSize(bytes: number): string {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return Math.round((bytes / Math.pow(k, i)) * 100) / 100 + ' ' + sizes[i];
  }

  private loadLatest(chatbotId: string): void {
    this.chatbotService.getLatestExport(chatbotId).subscribe({
      next: (latest) => this.latest.set(latest),
      error: (error) => {
        console.error('Error loading chatbot export:', error);
        this.errorKey.set('chatbotArchive.export.loadFailed');
      },
    });
  }
}
