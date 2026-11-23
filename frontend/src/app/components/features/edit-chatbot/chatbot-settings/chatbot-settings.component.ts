import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import {
  ChatbotItem,
  ReindexFrequency,
} from '../../../../interfaces/chatbot-i';
import { ChatbotService } from '../../../../services/chatbot/chatbot.service';
import { ConfirmDialogComponent } from '../../../shared/components/confirm-dialog/confirm-dialog.component';
import { ChatbotExportComponent } from '../chatbot-export/chatbot-export.component';

// Chatbot settings saved by an on/off switch.
type ChatbotToggle = 'enabled' | 'api_enabled' | 'persist_session' | 'pii_filter_enabled';

// Weekdays of a reindex schedule, 0=Monday (APScheduler convention).
export const DAYS_OF_WEEK: readonly { value: number; labelKey: string }[] = [
  { value: 0, labelKey: 'editChatbot.dayMonday' },
  { value: 1, labelKey: 'editChatbot.dayTuesday' },
  { value: 2, labelKey: 'editChatbot.dayWednesday' },
  { value: 3, labelKey: 'editChatbot.dayThursday' },
  { value: 4, labelKey: 'editChatbot.dayFriday' },
  { value: 5, labelKey: 'editChatbot.daySaturday' },
  { value: 6, labelKey: 'editChatbot.daySunday' },
];

@Component({
  selector: 'app-chatbot-settings',
  imports: [FormsModule, TranslatePipe],
  templateUrl: './chatbot-settings.component.html',
  styleUrl: './chatbot-settings.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChatbotSettingsComponent {
  private chatbotService = inject(ChatbotService);

  // value just copied: shows a short "Copied" confirmation by its button
  copied = signal<'url' | 'endpoint' | 'token' | null>(null);
  private copiedTimer?: ReturnType<typeof setTimeout>;
  private clearCopiedTimer = inject(DestroyRef).onDestroy(() =>
    clearTimeout(this.copiedTimer)
  );

  chatbot = input.required<ChatbotItem>();

  chatbotChange = output<ChatbotItem>();
  showQRModal = output<void>();

  isEditingPassword = signal(false);
  editPasswordValue = signal('');
  readonly passwordMin = 6;
  // in clear unless the teacher hides it: typed once, never shown again
  passwordVisible = signal(true);
  passwordLongEnough = computed(() => this.editPasswordValue().trim().length >= this.passwordMin);
  showPasswordInput = signal(false);

  // Access level to restore when the password form is cancelled before a
  // password was saved. null while the form edits an existing password.
  private accessLevelBeforePassword = signal<ChatbotItem['access_level'] | null>(
    null
  );

  showApiToken = signal(false);

  isRotatingApiToken = signal(false);

  maskedToken = computed(() => {
    const token = this.chatbot().chatbot_token;
    if (!token || this.showToken()) return token || '';
    if (token.length <= 24) return '•'.repeat(token.length);
    return (
      token.slice(0, 12) + '•'.repeat(token.length - 24) + token.slice(-12)
    );
  });

  maskedApiToken = computed(() => {
    const token = this.chatbot().api_token;
    if (this.showApiToken()) return token;
    if (token.length <= 8) return '•'.repeat(token.length);
    return token.slice(0, 4) + '•'.repeat(token.length - 8) + token.slice(-4);
  });

  apiEndpointUrl = computed(() => {
    const chatbotUrl = this.chatbot().chatbot_url;
    if (!chatbotUrl) return '';
    try {
      const url = new URL(chatbotUrl);
      return `${url.origin}/api/v1/chat/completions`;
    } catch {
      return '';
    }
  });

  updateAccessLevel(accessLevel: ChatbotItem['access_level']): void {
    const chatbot = this.chatbot();

    if (accessLevel === 'password') {
      this.accessLevelBeforePassword.set(chatbot.access_level);
      this.showPasswordInput.set(true);
      this.isEditingPassword.set(true);
      this.editPasswordValue.set('');
      this.passwordVisible.set(true);
      this.chatbotChange.emit({ ...chatbot, access_level: accessLevel });
      return;
    }

    this.accessLevelBeforePassword.set(null);
    this.showPasswordInput.set(false);
    this.isEditingPassword.set(false);

    this.chatbotService
      .updateChatbot(chatbot.id, {
        access_level: accessLevel,
        password: null,
      })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbotChange.emit(updatedChatbot);
        },
        error: (err) => {
          console.error('Error updating access level:', err);
          alert('Failed to update access level. Please try again.');
        },
      });
  }

  savePassword(): void {
    const chatbot = this.chatbot();
    const password = this.editPasswordValue().trim();

    if (!password) {
      alert('Please enter a password');
      return;
    }

    if (password.length < 6) {
      alert('Password must be at least 6 characters long');
      return;
    }

    this.chatbotService
      .updateChatbot(chatbot.id, {
        access_level: 'password',
        password: password,
      })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbotChange.emit(updatedChatbot);
          this.accessLevelBeforePassword.set(null);
          this.isEditingPassword.set(false);
          this.showPasswordInput.set(true);
        },
        error: (err) => {
          console.error('Error setting password:', err);
          alert('Failed to set password. Please try again.');
        },
      });
  }

  cancelPasswordEdit(): void {
    const previousAccessLevel = this.accessLevelBeforePassword();
    if (previousAccessLevel !== null) {
      this.chatbotChange.emit({
        ...this.chatbot(),
        access_level: previousAccessLevel,
      });
      this.accessLevelBeforePassword.set(null);
    }

    this.isEditingPassword.set(false);
    this.showPasswordInput.set(false);
    this.editPasswordValue.set('');
  }

  changePassword(): void {
    this.isEditingPassword.set(true);
    this.editPasswordValue.set('');
    this.passwordVisible.set(true);
  }

  // Shows the "Copied" confirmation next to a copy button for two seconds.
  private flashCopied(value: 'url' | 'endpoint' | 'token'): void {
    clearTimeout(this.copiedTimer);
    this.copied.set(value);
    this.copiedTimer = setTimeout(() => this.copied.set(null), 2000);
  }

  copyUrl(): void {
    const url = this.chatbot().chatbot_url;
    if (url) {
      navigator.clipboard
        .writeText(url)
        .then(() => this.flashCopied('url'))
        .catch((err) => {
          console.error('Failed to copy URL:', err);
        });
    }
  }

  toggleApiTokenVisibility(): void {
    this.showApiToken.update((show) => !show);
  }

  copyApiToken(): void {
    navigator.clipboard
      .writeText(this.chatbot().api_token)
      .then(() => this.flashCopied('token'))
      .catch((err) => {
        console.error('Failed to copy API token:', err);
      });
  }

  rotateApiToken(): void {
    if (this.isRotatingApiToken()) return;

    const chatbot = this.chatbot();
    const confirmed = window.confirm(
      this.translate.instant('editChatbot.rotateApiKeyConfirm')
    );
    if (!confirmed) return;

    this.isRotatingApiToken.set(true);
    this.chatbotService.rotateChatbotToken(chatbot.id).subscribe({
      next: (updatedChatbot) => {
        this.chatbotChange.emit({ ...chatbot, api_token: updatedChatbot.api_token });
        this.showApiToken.set(true);
        this.isRotatingApiToken.set(false);
      },
      error: (err) => {
        console.error('Error rotating API token:', err);
        alert(this.translate.instant('editChatbot.rotateApiKeyFailed'));
        this.isRotatingApiToken.set(false);
      },
    });
  }

  copyApiEndpoint(): void {
    const url = this.apiEndpointUrl();
    if (url) {
      navigator.clipboard
        .writeText(url)
        .then(() => this.flashCopied('endpoint'))
        .catch((err) => {
          console.error('Failed to copy API endpoint URL:', err);
        });
    }
  }

  toggleChatbotStatus(): void {
    const chatbot = this.chatbot();
    const newStatus = !chatbot.enabled;

    this.chatbotService
      .updateChatbot(chatbot.id, { enabled: newStatus })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbotChange.emit({ ...chatbot, enabled: updatedChatbot.enabled });
        },
        error: (err) => {
          console.error('Error toggling chatbot status:', err);
        },
      });
  }

  toggleApiEnabled(): void {
    const chatbot = this.chatbot();
    const newValue = !chatbot.api_enabled;

    this.chatbotService
      .updateChatbot(chatbot.id, { api_enabled: newValue })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbotChange.emit({ ...chatbot, api_enabled: updatedChatbot.api_enabled });
        },
        error: (err) => {
          console.error('Error toggling API access:', err);
        },
      });
  }

  togglePersistSession(): void {
    const chatbot = this.chatbot();
    const newValue = !chatbot.persist_session;

    this.chatbotService
      .updateChatbot(chatbot.id, { persist_session: newValue })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbotChange.emit({
            ...chatbot,
            persist_session: updatedChatbot.persist_session,
          });
        },
        error: (err) => {
          console.error('Error toggling session persistence:', err);
        },
      });
  }

  togglePiiFilter(): void {
    const chatbot = this.chatbot();
    const newValue = !chatbot.pii_filter_enabled;

    this.chatbotService
      .updateChatbot(chatbot.id, { pii_filter_enabled: newValue })
      .subscribe({
        next: (updatedChatbot) => {
          this.chatbotChange.emit({
            ...chatbot,
            pii_filter_enabled: updatedChatbot.pii_filter_enabled,
          });
        },
        error: (err) => {
          console.error('Error toggling PII filter:', err);
        },
      });
  }

  // Backend rejects reindex scheduling for file-only KBs since file edits
  // already trigger a reingest; Moodle courses and web pages can drift.
  hasRemoteDatasource = computed(() =>
    this.chatbot().datasource_types.some(
      (type) => type === 'MOODLE' || type === 'URL'
    )
  );

  scheduleEnabled = signal(false);
  scheduleFrequency = signal<ReindexFrequency>('weekly');
  scheduleDayOfWeek = signal(6);
  scheduleDayOfMonth = signal(1);
  scheduleHour = signal(6);
  scheduleMinute = signal(0);
  scheduleError = signal<string | null>(null);

  // Quarter-hour preset for the minute <select>.
  scheduleMinutePreset = computed(() => {
    const m = this.scheduleMinute();
    if (m < 15) return 0;
    if (m < 30) return 15;
    if (m < 45) return 30;
    return 45;
  });

  daysOfWeek = DAYS_OF_WEEK;

  daysOfMonth: readonly number[] = Array.from(
    { length: 28 },
    (_, i) => i + 1
  );

  hours: readonly number[] = Array.from({ length: 24 }, (_, i) => i);

  constructor() {
    effect(() => {
      const schedule = this.chatbot().reindex_schedule;
      this.scheduleEnabled.set(schedule.enabled);
      this.scheduleFrequency.set(schedule.frequency ?? 'weekly');
      this.scheduleDayOfWeek.set(schedule.day_of_week ?? 6);
      this.scheduleDayOfMonth.set(schedule.day_of_month ?? 1);
      this.scheduleHour.set(schedule.hour ?? 6);
      this.scheduleMinute.set(schedule.minute);
      this.scheduleError.set(null);
    });
  }

  toggleScheduleEnabled(): void {
    this.scheduleEnabled.set(!this.scheduleEnabled());
    this.persistSchedule();
  }

  onScheduleFrequencyChange(value: ReindexFrequency): void {
    this.scheduleFrequency.set(value);
    this.persistSchedule();
  }

  onScheduleDayOfWeekChange(value: number): void {
    this.scheduleDayOfWeek.set(value);
    this.persistSchedule();
  }

  onScheduleDayOfMonthChange(value: number): void {
    this.scheduleDayOfMonth.set(value);
    this.persistSchedule();
  }

  onScheduleHourChange(value: number): void {
    this.scheduleHour.set(value);
    this.persistSchedule();
  }

  onScheduleMinutePresetChange(value: number): void {
    this.scheduleMinute.set(value);
    this.persistSchedule();
  }

  private persistSchedule(): void {
    const chatbot = this.chatbot();
    const enabled = this.scheduleEnabled();
    const frequency = this.scheduleFrequency();

    const payload = {
      enabled,
      frequency: enabled ? frequency : null,
      day_of_week:
        enabled && frequency === 'weekly' ? this.scheduleDayOfWeek() : null,
      day_of_month:
        enabled && frequency === 'monthly' ? this.scheduleDayOfMonth() : null,
      hour: enabled ? this.scheduleHour() : null,
      minute: this.scheduleMinute(),
    };

    this.scheduleError.set(null);

    this.chatbotService.setReindexSchedule(chatbot.id, payload).subscribe({
      next: (schedule) => {
        this.chatbotChange.emit({ ...chatbot, reindex_schedule: schedule });
      },
      error: (err) => {
        console.error('Error saving reindex schedule:', err);
        this.scheduleError.set(
          err?.error?.detail ?? 'editChatbot.scheduleSaveFailed'
        );
      },
    });
  }
}
