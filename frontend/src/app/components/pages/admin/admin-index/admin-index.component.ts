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
  IndexMigrationResult,
  IndexState,
  IndexStatus,
  IndexStatusRow,
} from '../../../../services/admin/admin.service';
import { AdminNavComponent } from '../admin-nav/admin-nav.component';
import { ConfirmDialogComponent } from '../../../shared/components/confirm-dialog/confirm-dialog.component';
import {
  changedGroups,
  isMigratable,
  manifestSummary,
  usedWithin,
} from './index-config';

type StateFilter = IndexState | 'needs_migration' | 'all';

const REFRESH_INTERVAL_MS = 10000;
// A chatbot chatted with this recently gets a warning: it answers from a
// partial index while its collection is rebuilt.
const RECENT_CHAT_HOURS = 24;
// Most urgent first: stale collections already return wrong results.
const STATE_ORDER: IndexState[] = ['stale', 'outdated', 'unknown', 'current'];

@Component({
  selector: 'app-admin-index',
  imports: [
    AdminNavComponent,
    ConfirmDialogComponent,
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
        <h1>{{ 'admin.index.title' | translate }}</h1>
        <button class="btn btn-secondary" (click)="reload()">
          <img src="/icons/refresh.svg" alt="" width="16" height="16" />
          {{ 'admin.dashboard.refresh' | translate }}
        </button>
      </div>

      @if (error()) {
      <div class="error-banner">{{ error() }}</div>
      }

      @if (status(); as s) {
      <section class="card">
        <h2>{{ 'admin.index.desired' | translate }}</h2>
        <p class="mono">{{ summary(s.desired) }}</p>
        <p class="hint">{{ 'admin.index.explanation' | translate }}</p>
      </section>

      <div class="counts">
        @for (state of states; track state) {
        <button
          type="button"
          class="count-chip"
          [class]="'count-chip state-' + state"
          [class.selected]="stateFilter() === state"
          (click)="stateFilter.set(state)"
        >
          <span class="count">{{ s.counts[state] }}</span>
          {{ 'admin.index.state.' + state | translate }}
        </button>
        }
        <span class="queue-info">
          {{
            'admin.index.activeIngestionJobs'
              | translate : { count: s.active_ingestion_jobs }
          }}
        </span>
      </div>

      @if (results().length > 0) {
      <section class="card">
        <h2>{{ 'admin.index.results' | translate }}</h2>
        <ul class="results">
          @for (result of results(); track result.knowledge_base_id) {
          <li [class]="'outcome-' + result.outcome">
            <span class="name">{{ rowLabel(result.knowledge_base_id) }}</span>
            <span>{{ 'admin.index.outcome.' + result.outcome | translate }}</span>
            @if (result.error) {
            <span class="sub error-text">{{ result.error }}</span>
            }
          </li>
          }
        </ul>
      </section>
      }

      <div class="filters">
        <label>
          {{ 'admin.index.filterState' | translate }}
          <select
            [ngModel]="stateFilter()"
            (ngModelChange)="stateFilter.set($event)"
          >
            <option value="needs_migration">
              {{ 'admin.index.needsMigration' | translate }}
            </option>
            <option value="all">{{ 'admin.index.allStates' | translate }}</option>
            @for (state of states; track state) {
            <option [value]="state">
              {{ 'admin.index.state.' + state | translate }}
            </option>
            }
          </select>
        </label>
        <label>
          {{ 'admin.index.filterIdle' | translate }}
          <select
            [ngModel]="idleDays()"
            (ngModelChange)="idleDays.set(+$event)"
          >
            <option [value]="0">{{ 'admin.index.idleAny' | translate }}</option>
            @for (days of idleOptions; track days) {
            <option [value]="days">
              {{ 'admin.index.idleDays' | translate : { days } }}
            </option>
            }
          </select>
        </label>
        <label class="search">
          {{ 'admin.index.search' | translate }}
          <input
            type="search"
            [ngModel]="search()"
            (ngModelChange)="search.set($event)"
            [placeholder]="'admin.index.searchPlaceholder' | translate"
          />
        </label>
      </div>

      <div class="table-card">
        <table>
          <thead>
            <tr>
              <th></th>
              <th>{{ 'admin.index.chatbot' | translate }}</th>
              <th>{{ 'admin.index.owner' | translate }}</th>
              <th>{{ 'admin.index.builtWith' | translate }}</th>
              <th>{{ 'admin.index.stateColumn' | translate }}</th>
              <th>{{ 'admin.index.lastChat' | translate }}</th>
              <th>{{ 'admin.index.kbStatus' | translate }}</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            @for (row of visibleRows(); track row.knowledge_base_id) {
            <tr [class.selected]="selected().has(row.knowledge_base_id)">
              <td>
                <input
                  type="checkbox"
                  [attr.aria-label]="row.knowledge_base_name"
                  [checked]="selected().has(row.knowledge_base_id)"
                  [disabled]="!canSelect(row)"
                  (change)="toggle(row.knowledge_base_id)"
                />
              </td>
              <td>
                @for (chatbot of row.chatbots; track chatbot.id) {
                <div class="name">{{ chatbot.name }}</div>
                } @empty {
                <div class="name muted">{{ row.knowledge_base_name }}</div>
                <div class="sub">{{ 'admin.index.noChatbot' | translate }}</div>
                }
              </td>
              <td>
                @if (row.owner) {
                <div>{{ row.owner.name ?? row.owner.email }}</div>
                <div class="sub">{{ row.owner.email }}</div>
                } @else { - }
              </td>
              <td>
                @if (row.built) {
                <div class="mono small">{{ summary(row.built) }}</div>
                @if (changes(row).length > 0) {
                <div class="changes">
                  @for (change of changes(row); track change) {
                  <span class="tag">{{ change }}</span>
                  }
                </div>
                } } @else {
                <span class="muted">{{ 'admin.index.noManifest' | translate }}</span>
                }
              </td>
              <td>
                <span class="state-badge" [class]="'state-badge state-' + row.state">
                  {{ 'admin.index.state.' + row.state | translate }}
                </span>
              </td>
              <td>
                @if (row.last_chat_at) {
                <span [class.recent]="recentlyUsed(row)">
                  {{ row.last_chat_at | localizedDate : 'short' }}
                </span>
                } @else {
                <span class="muted">{{ 'admin.index.never' | translate }}</span>
                }
              </td>
              <td>
                <div>{{ row.knowledge_base_status }}</div>
                @if (row.last_sync_error) {
                <div class="sub error-text">{{ row.last_sync_error }}</div>
                }
              </td>
              <td>
                <div class="links">
                  @if (row.active_job_id) {
                  <a [routerLink]="['/admin/jobs', row.active_job_id]">
                    {{ 'admin.index.activeJob' | translate }}
                  </a>
                  }
                  <a
                    [routerLink]="['/admin/jobs']"
                    [queryParams]="{ knowledge_base_id: row.knowledge_base_id }"
                    >{{ 'admin.index.jobs' | translate }}</a
                  >
                </div>
              </td>
            </tr>
            } @empty {
            <tr>
              <td colspan="8" class="empty">
                {{ 'admin.index.noRows' | translate }}
              </td>
            </tr>
            }
          </tbody>
        </table>
      </div>

      <div class="action-bar">
        <span>
          {{
            'admin.index.selectedCount'
              | translate
                : { count: selected().size, max: s.max_per_migration }
          }}
        </span>
        <button
          type="button"
          class="btn btn-secondary"
          (click)="selectVisible()"
          [disabled]="selected().size >= s.max_per_migration"
        >
          {{ 'admin.index.selectVisible' | translate }}
        </button>
        <button
          type="button"
          class="btn btn-ghost"
          (click)="selected.set(emptySelection)"
          [disabled]="selected().size === 0"
        >
          {{ 'admin.index.clearSelection' | translate }}
        </button>
        <button
          type="button"
          class="btn btn-primary"
          (click)="requestMigrate()"
          [disabled]="selected().size === 0 || migrating()"
        >
          {{ 'admin.index.migrate' | translate : { count: selected().size } }}
        </button>
      </div>

      } @else if (!error()) {
      <div class="loading-container">
        <div class="loading-spinner"></div>
      </div>
      }

      @if (pendingMigration(); as pending) {
      <app-confirm-dialog
        [title]="'admin.index.confirmMigrateTitle' | translate"
        [message]="'admin.index.confirmMigrate' | translate : { count: pending.ids.length }"
        [cancelLabel]="'admin.index.confirmMigrateCancel' | translate"
        [confirmLabel]="'admin.index.confirmMigrateConfirm' | translate"
        confirmClass="btn-primary"
        (confirmed)="migrate(pending.ids)"
        (cancelled)="pendingMigration.set(null)"
      >
        @if (pending.recent > 0) {
        <p class="error-text">
          {{ 'admin.index.confirmMigrateRecent' | translate : { recent: pending.recent } }}
        </p>
        }
      </app-confirm-dialog>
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
      justify-content: space-between;
      align-items: center;
      margin-bottom: 1.5rem;

      h1 {
        margin: 0;
        font-size: 2rem;
        font-weight: 700;
      }
    }

    .card,
    .table-card {
      background: white;
      border-radius: 12px;
      border: 1px solid #e2e8f0;
      padding: 1.25rem 1.5rem;
      margin-bottom: 1.5rem;

      h2 {
        margin: 0 0 0.5rem 0;
        font-size: 1.125rem;
        font-weight: 600;
      }
    }

    .table-card {
      padding: 0;
      overflow-x: auto;
    }

    .mono {
      font-family: ui-monospace, monospace;
      margin: 0;
    }

    .small {
      font-size: 0.8125rem;
    }

    .hint,
    .sub,
    .muted {
      color: #64748b;
      font-size: 0.875rem;
    }

    .hint {
      margin: 0.5rem 0 0 0;
    }

    .error-text {
      color: #b91c1c;
    }

    .error-banner {
      padding: 1rem;
      margin-bottom: 1.5rem;
      border-radius: 8px;
      background: #fef2f2;
      border: 1px solid #fecaca;
      color: #b91c1c;
    }

    .counts {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.75rem;
      margin-bottom: 1rem;

      .queue-info {
        margin-left: auto;
        color: #64748b;
        font-size: 0.875rem;
      }
    }

    .count-chip {
      display: inline-flex;
      align-items: center;
      gap: 0.5rem;
      padding: 0.5rem 0.875rem;
      border-radius: 999px;
      border: 1px solid #e2e8f0;
      background: white;
      cursor: pointer;
      font-size: 0.875rem;

      .count {
        font-weight: 700;
        font-size: 1rem;
      }

      &.selected {
        border-color: #3b82f6;
        box-shadow: 0 0 0 1px #3b82f6;
      }
    }

    .filters {
      display: flex;
      flex-wrap: wrap;
      gap: 1rem;
      margin-bottom: 1rem;

      label {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;
        font-size: 0.875rem;
        color: #475569;
      }

      .search {
        flex: 1;
        min-width: 220px;
      }

      select,
      input {
        padding: 0.5rem;
        border: 1px solid #cbd5e1;
        border-radius: 6px;
        background: white;
      }
    }

    table {
      width: 100%;
      // phones: scroll sideways in .table-card instead of squeezing columns
      min-width: 48rem;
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

      tr.selected td {
        background: #eff6ff;
      }

      .name {
        font-weight: 600;
      }

      .links {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;
        white-space: nowrap;
      }

      .empty {
        text-align: center;
        color: #64748b;
        padding: 2rem;
      }
    }

    .changes {
      display: flex;
      flex-wrap: wrap;
      gap: 0.25rem;
      margin-top: 0.25rem;

      .tag {
        font-size: 0.75rem;
        padding: 0.125rem 0.5rem;
        border-radius: 4px;
        background: #fef3c7;
        color: #92400e;
      }
    }

    .state-badge {
      padding: 0.25rem 0.625rem;
      border-radius: 6px;
      font-size: 0.8125rem;
      font-weight: 500;
      white-space: nowrap;
    }

    .state-stale {
      background: #fef2f2;
      color: #b91c1c;
    }

    .state-outdated {
      background: #fef3c7;
      color: #92400e;
    }

    .state-unknown {
      background: #f1f5f9;
      color: #475569;
    }

    .state-current {
      background: #f0fdf4;
      color: #166534;
    }

    .recent {
      color: #b45309;
      font-weight: 600;
    }

    .action-bar {
      position: sticky;
      bottom: 0;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.75rem;
      padding: 1rem 1.5rem;
      margin-bottom: 1.5rem;
      background: white;
      border: 1px solid #e2e8f0;
      border-radius: 12px;
      box-shadow: 0 -4px 12px rgba(0, 0, 0, 0.04);

      span {
        margin-right: auto;
        font-weight: 500;
      }
    }

    .results {
      list-style: none;
      padding: 0;
      margin: 0;
      display: flex;
      flex-direction: column;
      gap: 0.5rem;

      li {
        display: flex;
        flex-wrap: wrap;
        gap: 0.75rem;
        padding: 0.5rem 0.75rem;
        border-radius: 6px;
        background: #f8fafc;
      }

      .outcome-started {
        background: #f0fdf4;
      }

      .outcome-failed {
        background: #fef2f2;
      }
    }

    .loading-container {
      display: flex;
      justify-content: center;
      padding: 4rem 2rem;
    }
  `,
})
export class AdminIndexComponent {
  private adminService = inject(AdminService);
  private translate = inject(TranslateService);

  readonly states: IndexState[] = STATE_ORDER;
  readonly idleOptions = [1, 7, 30];
  readonly emptySelection: ReadonlySet<string> = new Set();
  readonly summary = manifestSummary;

  status = signal<IndexStatus | null>(null);
  error = signal<string | null>(null);
  migrating = signal(false);
  // migration waiting for the admin to confirm: the selected ids, and how
  // many of them were chatted with recently
  pendingMigration = signal<{ ids: string[]; recent: number } | null>(null);
  results = signal<IndexMigrationResult[]>([]);
  selected = signal<ReadonlySet<string>>(this.emptySelection);

  stateFilter = signal<StateFilter>('needs_migration');
  idleDays = signal(0);
  search = signal('');

  visibleRows = computed(() => {
    const status = this.status();
    if (!status) return [];
    const filter = this.stateFilter();
    const idleHours = this.idleDays() * 24;
    const query = this.search().trim().toLowerCase();
    const now = Date.now();
    return status.rows
      .filter((row) =>
        filter === 'all'
          ? true
          : filter === 'needs_migration'
          ? row.state !== 'current'
          : row.state === filter
      )
      .filter((row) => idleHours === 0 || !usedWithin(row, idleHours, now))
      .filter((row) => query === '' || this.matches(row, query))
      .sort(
        (a, b) =>
          STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state) ||
          this.rowLabel(a.knowledge_base_id).localeCompare(
            this.rowLabel(b.knowledge_base_id)
          )
      );
  });

  constructor() {
    timer(0, REFRESH_INTERVAL_MS)
      .pipe(takeUntilDestroyed())
      .subscribe(() => this.reload());
  }

  reload(): void {
    this.adminService.getIndexStatus().subscribe({
      next: (status) => this.applyStatus(status),
      error: () => this.error.set(this.translate.instant('admin.index.loadError')),
    });
  }

  changes(row: IndexStatusRow): string[] {
    const desired = this.status()?.desired;
    return row.built && desired ? changedGroups(row.built, desired) : [];
  }

  recentlyUsed(row: IndexStatusRow): boolean {
    return usedWithin(row, RECENT_CHAT_HOURS, Date.now());
  }

  canSelect(row: IndexStatusRow): boolean {
    const max = this.status()?.max_per_migration ?? 0;
    const selected = this.selected();
    return (
      isMigratable(row) &&
      (selected.has(row.knowledge_base_id) || selected.size < max)
    );
  }

  toggle(knowledgeBaseId: string): void {
    const next = new Set(this.selected());
    if (next.has(knowledgeBaseId)) {
      next.delete(knowledgeBaseId);
    } else {
      next.add(knowledgeBaseId);
    }
    this.selected.set(next);
  }

  // Adds visible migratable rows, in display order, up to the request cap.
  selectVisible(): void {
    const max = this.status()?.max_per_migration ?? 0;
    const next = new Set(this.selected());
    for (const row of this.visibleRows()) {
      if (next.size >= max) break;
      if (isMigratable(row)) next.add(row.knowledge_base_id);
    }
    this.selected.set(next);
  }

  // Opens the confirm dialog for the current selection, counting the
  // knowledge bases chatted with recently for its warning.
  requestMigrate(): void {
    const ids = [...this.selected()];
    const recent = ids.filter((id) => {
      const row = this.findRow(id);
      return row !== undefined && this.recentlyUsed(row);
    }).length;
    this.pendingMigration.set({ ids, recent });
  }

  // Runs once the admin confirms the dialog, on the ids it was opened for.
  migrate(ids: string[]): void {
    this.pendingMigration.set(null);
    this.migrating.set(true);
    this.adminService.migrateIndex(ids).subscribe({
      next: ({ results }) => {
        this.results.set(results);
        this.selected.set(this.emptySelection);
        this.migrating.set(false);
        this.reload();
      },
      error: () => {
        this.error.set(this.translate.instant('admin.index.migrateError'));
        this.migrating.set(false);
      },
    });
  }

  rowLabel(knowledgeBaseId: string): string {
    const row = this.findRow(knowledgeBaseId);
    if (!row) return knowledgeBaseId;
    return row.chatbots.map((c) => c.name).join(', ') || row.knowledge_base_name;
  }

  private findRow(knowledgeBaseId: string): IndexStatusRow | undefined {
    return this.status()?.rows.find(
      (row) => row.knowledge_base_id === knowledgeBaseId
    );
  }

  private matches(row: IndexStatusRow, query: string): boolean {
    return [
      row.knowledge_base_name,
      row.owner?.email ?? '',
      row.owner?.name ?? '',
      ...row.chatbots.map((c) => c.name),
    ].some((text) => text.toLowerCase().includes(query));
  }

  // Keeps only selected rows that can still be migrated after a refresh.
  private applyStatus(status: IndexStatus): void {
    this.status.set(status);
    this.error.set(null);
    const migratable = new Set(
      status.rows.filter(isMigratable).map((row) => row.knowledge_base_id)
    );
    this.selected.set(
      new Set([...this.selected()].filter((id) => migratable.has(id)))
    );
  }
}
