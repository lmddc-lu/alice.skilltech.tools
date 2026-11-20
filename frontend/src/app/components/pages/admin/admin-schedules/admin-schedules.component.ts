import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';
import {
  AdminService,
  ScheduledChatbot,
  ScheduledChatbotsData,
} from '../../../../services/admin/admin.service';
import { DAYS_OF_WEEK } from '../../../features/edit-chatbot/chatbot-settings/chatbot-settings.component';
import { ConfirmDialogComponent } from '../../../shared/components/confirm-dialog/confirm-dialog.component';
import { AdminNavComponent } from '../admin-nav/admin-nav.component';

// Scheduled chatbots with what the table shows about their schedule.
interface ScheduleRow extends ScheduledChatbot {
  dayKey: string;
  // HH:mm in the scheduler timezone (SCHEDULER_TIMEZONE)
  time: string;
}

function toRow(row: ScheduledChatbot): ScheduleRow {
  const { day_of_week, hour, minute } = row.schedule;
  return {
    ...row,
    dayKey: DAYS_OF_WEEK.find((day) => day.value === day_of_week)?.labelKey ?? '',
    time: `${String(hour ?? 0).padStart(2, '0')}:${String(minute).padStart(2, '0')}`,
  };
}

@Component({
  selector: 'app-admin-schedules',
  imports: [
    AdminNavComponent,
    ConfirmDialogComponent,
    FormsModule,
    LocalizedDatePipe,
    TranslatePipe,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="admin-page">
      <app-admin-nav />

      <div class="page-header">
        <h1>{{ 'admin.schedules.title' | translate }}</h1>
        <div class="header-actions">
          <select
            [ngModel]="inactiveDays()"
            (ngModelChange)="setInactiveDays(+$event)"
            [attr.aria-label]="'admin.schedules.threshold' | translate"
          >
            @for (option of dayOptions; track option) {
            <option [value]="option">
              {{ 'admin.schedules.noChatFor' | translate : { days: option } }}
            </option>
            }
          </select>
          <button class="btn btn-secondary" (click)="reload()">
            <img src="/icons/refresh.svg" alt="" width="16" height="16" />
            {{ 'admin.dashboard.refresh' | translate }}
          </button>
        </div>
      </div>

      <p class="hint">{{ 'admin.schedules.intro' | translate }}</p>

      @if (error()) {
      <div class="error-banner" role="alert">{{ error() }}</div>
      }
      @if (disableFailed()) {
      <div class="error-banner" role="alert">
        {{ 'admin.schedules.disableFailed' | translate }}
      </div>
      }

      @if (data(); as d) {
      <p class="summary">
        {{
          'admin.schedules.summary'
            | translate
              : { inactive: inactiveCount(), total: d.rows.length, days: d.inactive_days }
        }}
      </p>

      <div class="table-card">
        <table>
          <thead>
            <tr>
              <th>{{ 'admin.schedules.chatbot' | translate }}</th>
              <th>{{ 'admin.schedules.owner' | translate }}</th>
              <th>{{ 'admin.schedules.schedule' | translate }}</th>
              <th>{{ 'admin.schedules.lastChat' | translate }}</th>
              <th>{{ 'admin.schedules.chatCount' | translate }}</th>
              <th>{{ 'admin.schedules.lastSync' | translate }}</th>
              <th>{{ 'admin.schedules.status' | translate }}</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            @for (row of rows(); track row.chatbot.id) {
            <tr>
              <td>{{ row.chatbot.name }}</td>
              <td>
                <div>{{ row.owner.name ?? row.owner.email }}</div>
                @if (row.owner.name) {
                <div class="muted">{{ row.owner.email }}</div>
                }
              </td>
              <td>
                @if (row.schedule.frequency === 'monthly') {
                {{
                  'admin.schedules.monthly'
                    | translate : { day: row.schedule.day_of_month, time: row.time }
                }}
                } @else {
                {{
                  'admin.schedules.weekly'
                    | translate : { day: (row.dayKey | translate), time: row.time }
                }}
                }
              </td>
              <td class="nowrap">
                @if (row.last_chat_at) {
                {{ row.last_chat_at | localizedDate : 'short' }}
                } @else if (row.chat_request_count > 0) {
                <span class="muted">{{ 'admin.schedules.lastChatUnknown' | translate }}</span>
                } @else {
                <span class="muted">{{ 'admin.schedules.never' | translate }}</span>
                }
              </td>
              <td>{{ row.chat_request_count }}</td>
              <td class="nowrap">
                @if (row.last_sync) {
                {{ row.last_sync | localizedDate : 'short' }}
                } @else {
                <span class="muted">-</span>
                }
              </td>
              <td>
                @if (row.inactive) {
                <span class="badge badge-inactive">
                  {{ 'admin.schedules.inactive' | translate }}
                </span>
                } @else {
                <span class="badge badge-active">
                  {{ 'admin.schedules.active' | translate }}
                </span>
                }
              </td>
              <td>
                <button
                  class="btn btn-secondary btn-sm"
                  [disabled]="disablingId() === row.chatbot.id"
                  (click)="pendingDisable.set(row)"
                >
                  {{ 'admin.schedules.disable' | translate }}
                </button>
              </td>
            </tr>
            } @empty {
            <tr>
              <td colspan="8" class="empty">
                {{ 'admin.schedules.none' | translate }}
              </td>
            </tr>
            }
          </tbody>
        </table>
      </div>
      } @else if (!error()) {
      <div class="loading-container">
        <div class="loading-spinner"></div>
      </div>
      }

      @if (pendingDisable(); as row) {
      <app-confirm-dialog
        [title]="'admin.schedules.confirm.title' | translate"
        [message]="
          'admin.schedules.confirm.body' | translate : { name: row.chatbot.name }
        "
        [cancelLabel]="'admin.schedules.confirm.cancel' | translate"
        [confirmLabel]="'admin.schedules.confirm.confirm' | translate"
        confirmClass="btn-error"
        (confirmed)="disableSchedule(row.chatbot.id)"
        (cancelled)="pendingDisable.set(null)"
      />
      }
    </div>
  `,
  styles: `
    .admin-page {
      padding: 2rem;
      max-width: 1400px;
      margin: 0 auto;
      background-color: aliceblue;
    }

    .page-header {
      display: flex;
      // phones: the threshold picker and Refresh go under the title
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 1rem;
      margin-bottom: 1rem;

      h1 {
        margin: 0;
        font-size: 2rem;
        font-weight: 700;
      }

      .header-actions {
        display: flex;
        gap: 0.75rem;
        align-items: center;
      }

      select {
        padding: 0.5rem;
        border: 1px solid #cbd5e1;
        border-radius: 6px;
        background: white;
      }
    }

    .hint {
      color: #64748b;
      font-size: 0.875rem;
      margin: 0 0 1.5rem;
    }

    .summary {
      font-weight: 600;
      margin: 0 0 1rem;
    }

    .error-banner {
      padding: 1rem;
      margin-bottom: 1.5rem;
      border-radius: 8px;
      background: #fef2f2;
      border: 1px solid #fecaca;
      color: #b91c1c;
    }

    .table-card {
      background: white;
      border-radius: 12px;
      border: 1px solid #e2e8f0;
      overflow-x: auto;
    }

    table {
      width: 100%;
      border-collapse: collapse;

      th,
      td {
        padding: 0.75rem 1rem;
        text-align: left;
        border-bottom: 1px solid #f1f5f9;
        vertical-align: top;
      }

      th {
        font-size: 0.8125rem;
        color: #64748b;
        font-weight: 600;
        background: #f8fafc;
      }

      .nowrap {
        white-space: nowrap;
      }

      .muted {
        color: #64748b;
        font-size: 0.8125rem;
      }

      .empty {
        text-align: center;
        color: #64748b;
        padding: 2rem;
      }
    }

    .badge {
      padding: 0.25rem 0.625rem;
      border-radius: 6px;
      font-size: 0.8125rem;
      font-weight: 500;
      white-space: nowrap;
    }

    .badge-inactive {
      background: #fef3c7;
      color: #92400e;
    }

    .badge-active {
      background: #dcfce7;
      color: #166534;
    }

    .loading-container {
      display: flex;
      justify-content: center;
      padding: 4rem 2rem;
    }
  `,
})
export class AdminSchedulesComponent {
  private adminService = inject(AdminService);
  private translate = inject(TranslateService);

  readonly dayOptions = [7, 30, 90, 180];

  data = signal<ScheduledChatbotsData | null>(null);
  error = signal<string | null>(null);
  inactiveDays = signal(30);
  // row whose disable button was clicked, waiting for the admin to confirm
  pendingDisable = signal<ScheduledChatbot | null>(null);
  disablingId = signal<string | null>(null);
  disableFailed = signal(false);

  rows = computed(() => (this.data()?.rows ?? []).map(toRow));
  inactiveCount = computed(
    () => (this.data()?.rows ?? []).filter((row) => row.inactive).length
  );

  constructor() {
    this.reload();
  }

  reload(): void {
    this.adminService.getScheduledChatbots(this.inactiveDays()).subscribe({
      next: (data) => {
        this.data.set(data);
        this.error.set(null);
      },
      error: () =>
        this.error.set(this.translate.instant('admin.schedules.loadError')),
    });
  }

  setInactiveDays(days: number): void {
    this.inactiveDays.set(days);
    this.reload();
  }

  // Runs once the admin confirms the dialog.
  disableSchedule(chatbotId: string): void {
    this.pendingDisable.set(null);
    this.disableFailed.set(false);
    this.disablingId.set(chatbotId);
    this.adminService.disableSchedule(chatbotId).subscribe({
      next: () => {
        this.disablingId.set(null);
        this.reload();
      },
      error: () => {
        this.disablingId.set(null);
        this.disableFailed.set(true);
      },
    });
  }
}
