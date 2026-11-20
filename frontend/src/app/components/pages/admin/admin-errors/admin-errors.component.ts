import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { timer } from 'rxjs';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';
import {
  AdminService,
  ErrorsData,
} from '../../../../services/admin/admin.service';
import { AdminNavComponent } from '../admin-nav/admin-nav.component';
import { ErrorSource, toTimeline } from './error-timeline';

const REFRESH_INTERVAL_MS = 30000;
// Entries fetched per source; the summary counts all of them.
const ENTRIES_PER_SOURCE = 100;

@Component({
  selector: 'app-admin-errors',
  imports: [
    AdminNavComponent,
    FormsModule,
    LocalizedDatePipe,
    RouterLink,
    TranslatePipe,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="admin-page">
      <app-admin-nav />

      <div class="page-header">
        <h1>{{ 'admin.errors.title' | translate }}</h1>
        <div class="header-actions">
          <select
            [ngModel]="hours()"
            (ngModelChange)="setHours(+$event)"
            [attr.aria-label]="'admin.errors.period' | translate"
          >
            @for (option of hourOptions; track option) {
            <option [value]="option">
              {{ 'admin.errors.lastHours.' + option | translate }}
            </option>
            }
          </select>
          <button class="btn btn-secondary" (click)="reload()">
            <img src="/icons/refresh.svg" alt="" width="16" height="16" />
            {{ 'admin.dashboard.refresh' | translate }}
          </button>
        </div>
      </div>

      @if (error()) {
      <div class="error-banner">{{ error() }}</div>
      }

      @if (data(); as d) {
      <div class="summary-grid">
        <button
          type="button"
          class="summary-card"
          [class.selected]="source() === 'chat'"
          (click)="toggleSource('chat')"
        >
          <span class="label">{{ 'admin.errors.source.chat' | translate }}</span>
          <span class="value">{{ d.summary.chat_errors }}</span>
          <span class="breakdown">
            @for (entry of chatKinds(); track entry[0]) {
            <span>{{ entry[0] }}: {{ entry[1] }}</span>
            }
          </span>
        </button>
        <button
          type="button"
          class="summary-card"
          [class.selected]="source() === 'job'"
          (click)="toggleSource('job')"
        >
          <span class="label">{{ 'admin.errors.source.job' | translate }}</span>
          <span class="value">{{ d.summary.job_failures }}</span>
        </button>
        <button
          type="button"
          class="summary-card"
          [class.selected]="source() === 'file'"
          (click)="toggleSource('file')"
        >
          <span class="label">{{ 'admin.errors.source.file' | translate }}</span>
          <span class="value">{{ d.summary.file_failures }}</span>
          <span class="breakdown">
            @for (entry of fileCodes(); track entry[0]) {
            <span>{{ entry[0] }}: {{ entry[1] }}</span>
            }
          </span>
        </button>
      </div>

      <div class="table-card">
        <table>
          <thead>
            <tr>
              <th>{{ 'admin.errors.time' | translate }}</th>
              <th>{{ 'admin.errors.sourceColumn' | translate }}</th>
              <th>{{ 'admin.errors.chatbot' | translate }}</th>
              <th>{{ 'admin.errors.kind' | translate }}</th>
              <th>{{ 'admin.errors.message' | translate }}</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            @for (entry of entries(); track entry.source + entry.id) {
            <tr>
              <td class="nowrap">{{ entry.occurredAt | localizedDate : 'short' }}</td>
              <td>
                <span class="source-badge" [class]="'source-badge source-' + entry.source">
                  {{ 'admin.errors.source.' + entry.source | translate }}
                </span>
              </td>
              <td>{{ entry.chatbot?.name ?? '-' }}</td>
              <td class="mono">{{ entry.kind }}</td>
              <td class="message">
                <div>{{ entry.message }}</div>
                @if (entry.detail) {
                <details>
                  <summary>{{ 'admin.errors.detail' | translate }}</summary>
                  <pre>{{ entry.detail }}</pre>
                </details>
                }
              </td>
              <td>
                @if (entry.jobId) {
                <a [routerLink]="['/admin/jobs', entry.jobId]">
                  {{ 'admin.errors.viewJob' | translate }}
                </a>
                }
              </td>
            </tr>
            } @empty {
            <tr>
              <td colspan="6" class="empty">
                {{ 'admin.errors.none' | translate }}
              </td>
            </tr>
            }
          </tbody>
        </table>
      </div>
      @if (truncated()) {
      <p class="hint">
        {{ 'admin.errors.truncated' | translate : { count: entriesPerSource } }}
      </p>
      } } @else if (!error()) {
      <div class="loading-container">
        <div class="loading-spinner"></div>
      </div>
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
      // phones: the period picker and Refresh go under the title
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 1rem;
      margin-bottom: 1.5rem;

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

    .error-banner {
      padding: 1rem;
      margin-bottom: 1.5rem;
      border-radius: 8px;
      background: #fef2f2;
      border: 1px solid #fecaca;
      color: #b91c1c;
    }

    .summary-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 1rem;
      margin-bottom: 1.5rem;
    }

    .summary-card {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: 0.25rem;
      padding: 1.25rem;
      background: white;
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      cursor: pointer;
      text-align: left;

      &.selected {
        border-color: #3b82f6;
        box-shadow: 0 0 0 1px #3b82f6;
      }

      .label {
        font-size: 0.875rem;
        color: #64748b;
      }

      .value {
        font-size: 1.875rem;
        font-weight: 700;
      }

      .breakdown {
        display: flex;
        flex-wrap: wrap;
        gap: 0.5rem;
        font-size: 0.8125rem;
        color: #64748b;
      }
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

      .mono {
        font-family: ui-monospace, monospace;
        font-size: 0.8125rem;
      }

      .message {
        // break-word lets the column shrink to a few letters on phones; the
        // table scrolls sideways in .table-card instead
        min-width: 16rem;
        max-width: 560px;
        word-break: break-word;

        summary {
          cursor: pointer;
          color: #64748b;
          font-size: 0.8125rem;
          margin-top: 0.25rem;
        }

        pre {
          white-space: pre-wrap;
          font-size: 0.75rem;
          background: #f8fafc;
          padding: 0.5rem;
          border-radius: 6px;
        }
      }

      .empty {
        text-align: center;
        color: #64748b;
        padding: 2rem;
      }
    }

    .source-badge {
      padding: 0.25rem 0.625rem;
      border-radius: 6px;
      font-size: 0.8125rem;
      font-weight: 500;
      white-space: nowrap;
    }

    .source-chat {
      background: #ede9fe;
      color: #5b21b6;
    }

    .source-job {
      background: #fef2f2;
      color: #b91c1c;
    }

    .source-file {
      background: #fef3c7;
      color: #92400e;
    }

    .hint {
      color: #64748b;
      font-size: 0.875rem;
    }

    .loading-container {
      display: flex;
      justify-content: center;
      padding: 4rem 2rem;
    }
  `,
})
export class AdminErrorsComponent {
  private adminService = inject(AdminService);
  private translate = inject(TranslateService);

  readonly hourOptions = [1, 24, 168, 720];
  readonly entriesPerSource = ENTRIES_PER_SOURCE;

  data = signal<ErrorsData | null>(null);
  error = signal<string | null>(null);
  hours = signal(24);
  source = signal<ErrorSource | null>(null);

  entries = computed(() => {
    const data = this.data();
    if (!data) return [];
    const source = this.source();
    return toTimeline(data).filter(
      (entry) => source === null || entry.source === source
    );
  });

  chatKinds = computed(() =>
    Object.entries(this.data()?.summary.chat_errors_by_kind ?? {})
  );

  fileCodes = computed(() =>
    Object.entries(this.data()?.summary.file_failures_by_code ?? {}).sort(
      (a, b) => b[1] - a[1]
    )
  );

  // Whether a source hit the per-source cap, so older errors are not listed.
  truncated = computed(() => {
    const data = this.data();
    if (!data) return false;
    return [data.jobs, data.files, data.chats].some(
      (list) => list.length >= ENTRIES_PER_SOURCE
    );
  });

  constructor() {
    timer(0, REFRESH_INTERVAL_MS)
      .pipe(takeUntilDestroyed())
      .subscribe(() => this.reload());
  }

  reload(): void {
    this.adminService.getErrors(this.hours(), ENTRIES_PER_SOURCE).subscribe({
      next: (data) => {
        this.data.set(data);
        this.error.set(null);
      },
      error: () =>
        this.error.set(this.translate.instant('admin.errors.loadError')),
    });
  }

  setHours(hours: number): void {
    this.hours.set(hours);
    this.reload();
  }

  toggleSource(source: ErrorSource): void {
    this.source.set(this.source() === source ? null : source);
  }
}
