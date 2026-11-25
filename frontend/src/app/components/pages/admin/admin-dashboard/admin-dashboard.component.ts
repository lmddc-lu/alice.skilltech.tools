import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { forkJoin, timer } from 'rxjs';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';
import {
  AdminService,
  DashboardData,
  ErrorsData,
  HealthStatus,
  IndexState,
  IndexStatus,
  Job,
} from '../../../../services/admin/admin.service';
import { toTimeline } from '../admin-errors/error-timeline';
import { AdminNavComponent } from '../admin-nav/admin-nav.component';

const REFRESH_INTERVAL_MS = 10000;
const LATEST_COUNT = 8;
const ERROR_WINDOW_HOURS = 24;

@Component({
  selector: 'app-admin-dashboard',
  imports: [AdminNavComponent, LocalizedDatePipe, RouterLink, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="admin-dashboard">
      <app-admin-nav />

      <div class="dashboard-header">
        <h1>{{ 'admin.dashboard.title' | translate }}</h1>
        <div class="header-actions">
          <button class="btn btn-secondary" (click)="loadData()">
            <img src="/icons/refresh.svg" alt="" width="16" height="16" />
            {{ 'admin.dashboard.refresh' | translate }}
          </button>
        </div>
      </div>

      @if (error()) {
      <div class="error-container">
        <p>{{ error() }}</p>
        <button class="btn btn-primary" (click)="loadData()">
          {{ 'admin.dashboard.retry' | translate }}
        </button>
      </div>
      }

      @if (dashboardData(); as dashboard) {
      <div class="health-banner" [class]="'health-banner ' + healthStatus()">
        <div class="health-icon">
          <img [src]="healthStatusIcon()" alt="" width="24" height="24" />
        </div>
        <div class="health-info">
          <h3>{{ 'admin.dashboard.systemHealth' | translate }}</h3>
          <p>{{ 'admin.dashboard.health.' + healthStatus() | translate }}</p>
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card">
          <div class="stat-icon total">
            <img src="/icons/package.svg" alt="" width="24" height="24" />
          </div>
          <div class="stat-content">
            <span class="stat-label">{{
              'admin.dashboard.totalJobs' | translate
            }}</span>
            <span class="stat-value">{{ dashboard.stats.total }}</span>
          </div>
        </div>

        <div class="stat-card">
          <div class="stat-icon success">
            <img src="/icons/check-circle.svg" alt="" width="24" height="24" />
          </div>
          <div class="stat-content">
            <span class="stat-label">{{
              'admin.dashboard.successRate' | translate
            }}</span>
            <span class="stat-value">{{ successRateDisplay() }}</span>
          </div>
        </div>

        <div class="stat-card">
          <div class="stat-icon running">
            <img src="/icons/refresh.svg" alt="" width="24" height="24" />
          </div>
          <div class="stat-content">
            <span class="stat-label">{{
              'admin.dashboard.activeJobs' | translate
            }}</span>
            <span class="stat-value">{{
              dashboard.stats.by_status.running || 0
            }}</span>
          </div>
        </div>

        <div class="stat-card">
          <div class="stat-icon failed">
            <img src="/icons/x-circle.svg" alt="" width="24" height="24" />
          </div>
          <div class="stat-content">
            <span class="stat-label">{{
              'admin.dashboard.failedJobs' | translate
            }}</span>
            <span class="stat-value">{{
              dashboard.stats.by_status.failed || 0
            }}</span>
          </div>
        </div>
      </div>

      <div class="overview-grid">
        @if (errors(); as e) {
        <div class="section-card">
          <div class="section-header">
            <h2>{{ 'admin.dashboard.errors24h' | translate }}</h2>
            <a routerLink="/admin/errors" class="btn btn-ghost">
              {{ 'admin.dashboard.viewAll' | translate }}
            </a>
          </div>
          <div class="count-row">
            <div class="count-item" [class.alert]="e.summary.chat_errors > 0">
              <span class="stat-label">{{ 'admin.errors.source.chat' | translate }}</span>
              <span class="stat-value">{{ e.summary.chat_errors }}</span>
            </div>
            <div class="count-item" [class.alert]="e.summary.job_failures > 0">
              <span class="stat-label">{{ 'admin.errors.source.job' | translate }}</span>
              <span class="stat-value">{{ e.summary.job_failures }}</span>
            </div>
            <div class="count-item" [class.alert]="e.summary.file_failures > 0">
              <span class="stat-label">{{ 'admin.errors.source.file' | translate }}</span>
              <span class="stat-value">{{ e.summary.file_failures }}</span>
            </div>
          </div>
        </div>
        }

        @if (indexStatus(); as index) {
        <div class="section-card">
          <div class="section-header">
            <h2>{{ 'admin.dashboard.indexConfig' | translate }}</h2>
            <a routerLink="/admin/index-migration" class="btn btn-ghost">
              {{ 'admin.dashboard.migrate' | translate }}
            </a>
          </div>
          <div class="count-row">
            @for (state of indexStates; track state) {
            <div class="count-item" [class.alert]="state === 'stale' && index.counts[state] > 0">
              <span class="stat-label">{{ 'admin.index.state.' + state | translate }}</span>
              <span class="stat-value">{{ index.counts[state] }}</span>
            </div>
            }
          </div>
        </div>
        }
      </div>

      @if (dashboard.active_jobs.length > 0) {
      <div class="section-card">
        <div class="section-header">
          <h2>{{ 'admin.dashboard.activeJobs' | translate }}</h2>
        </div>
        <div class="jobs-list">
          @for (job of dashboard.active_jobs; track job.id) {
          <div class="job-item" [routerLink]="['/admin/jobs', job.id]">
            <div class="job-icon">
              <img [src]="getJobTypeIcon(job.job_type)" alt="" width="20" height="20" />
            </div>
            <div class="job-info">
              <span class="job-type">{{ job.job_type }}</span>
              <span class="job-id">{{ job.id }}</span>
            </div>
            @if (job.progress) {
            <div class="job-progress">
              <div class="progress-bar">
                <div
                  class="progress-fill"
                  [style.width.%]="job.progress.percentage"
                ></div>
              </div>
              <span class="progress-text">{{ job.progress.percentage }}%</span>
            </div>
            }
            <span class="job-status" [class]="'job-status status-' + job.status">
              {{ job.status }}
            </span>
          </div>
          }
        </div>
      </div>
      }

      <div class="overview-grid">
        <div class="section-card">
          <div class="section-header">
            <h2>{{ 'admin.dashboard.latestJobs' | translate }}</h2>
            <a routerLink="/admin/jobs" class="btn btn-ghost">
              {{ 'admin.dashboard.viewAll' | translate }}
            </a>
          </div>
          <table class="latest-table">
            <tbody>
              @for (job of latestJobs(); track job.id) {
              <tr class="clickable" [routerLink]="['/admin/jobs', job.id]">
                <td class="nowrap muted">{{ job.created_at | localizedDate : 'short' }}</td>
                <td>{{ job.job_type }}</td>
                <td>
                  <span class="job-status" [class]="'job-status status-' + job.status">
                    {{ job.status }}
                  </span>
                </td>
              </tr>
              } @empty {
              <tr><td class="muted">{{ 'admin.jobs.noJobs' | translate }}</td></tr>
              }
            </tbody>
          </table>
        </div>

        <div class="section-card">
          <div class="section-header">
            <h2>{{ 'admin.dashboard.latestErrors' | translate }}</h2>
            <a routerLink="/admin/errors" class="btn btn-ghost">
              {{ 'admin.dashboard.viewAll' | translate }}
            </a>
          </div>
          <table class="latest-table">
            <tbody>
              @for (entry of latestErrors(); track entry.source + entry.id) {
              <tr>
                <td class="nowrap muted">{{ entry.occurredAt | localizedDate : 'short' }}</td>
                <td>{{ 'admin.errors.source.' + entry.source | translate }}</td>
                <td>{{ entry.chatbot?.name ?? '-' }}</td>
                <td class="message">{{ entry.message }}</td>
              </tr>
              } @empty {
              <tr><td class="muted">{{ 'admin.errors.none' | translate }}</td></tr>
              }
            </tbody>
          </table>
        </div>
      </div>

      @if (health()?.queues?.length) {
      <div class="section-card">
        <div class="section-header">
          <h2>{{ 'admin.dashboard.queueStatus' | translate }}</h2>
        </div>
        <div class="queues-grid">
          @for (queue of health()!.queues; track queue.name) {
          <div class="queue-card" [class.warning]="!queue.is_healthy">
            <div class="queue-header">
              <span class="queue-name">{{ queue.name }}</span>
              @if (!queue.is_healthy) {
              <span class="queue-warning">
                <img src="/icons/alert-triangle.svg" alt="" width="16" height="16" />
              </span>
              }
            </div>
            <div class="queue-stats">
              <div class="queue-stat">
                <span class="stat-label">Ready</span>
                <span class="stat-value">{{ queue.messages_ready }}</span>
              </div>
              <div class="queue-stat">
                <span class="stat-label">Unacked</span>
                <span class="stat-value">{{ queue.messages_unacked }}</span>
              </div>
              <div class="queue-stat">
                <span class="stat-label">Consumers</span>
                <span class="stat-value">{{ queue.consumers }}</span>
              </div>
            </div>
            @if (queue.warning) {
            <p class="queue-warning-message">{{ queue.warning }}</p>
            }
          </div>
          }
        </div>
      </div>
      }
      } @else if (!error()) {
      <div class="loading-container">
        <div class="loading-spinner"></div>
        <p>{{ 'admin.dashboard.loading' | translate }}</p>
      </div>
      }
    </div>
  `,
  styles: `
    .admin-dashboard {
      padding: 2rem;
      max-width: 1400px;
      margin: 0 auto;
      background-color: aliceblue;
    }

    .dashboard-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 2rem;

      h1 {
        margin: 0;
        font-size: 2rem;
        font-weight: 700;
      }
    }

    .health-banner {
      display: flex;
      align-items: center;
      gap: 1rem;
      padding: 1.5rem;
      border-radius: 12px;
      margin-bottom: 2rem;
      border: 2px solid;

      &.healthy {
        background: #f0fdf4;
        border-color: #22c55e;
      }

      &.degraded {
        background: #fffbeb;
        border-color: #f59e0b;
      }

      &.unhealthy {
        background: #fef2f2;
        border-color: #ef4444;
      }

      .health-icon {
        display: flex;
        align-items: center;
        justify-content: center;
      }

      .health-info {
        h3 {
          margin: 0 0 0.25rem 0;
          font-size: 1.125rem;
          font-weight: 600;
        }

        p {
          margin: 0;
          color: #64748b;
        }
      }
    }

    .stats-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
      gap: 1.5rem;
      margin-bottom: 2rem;
    }

    .stat-card {
      display: flex;
      align-items: center;
      gap: 1rem;
      padding: 1.5rem;
      background: white;
      border-radius: 12px;
      border: 1px solid #e2e8f0;

      .stat-icon {
        display: flex;
        align-items: center;
        justify-content: center;
        width: 48px;
        height: 48px;
        border-radius: 10px;

        &.total {
          background: #f0f9ff;
        }
        &.success {
          background: #f0fdf4;
        }
        &.running {
          background: #fef3c7;
        }
        &.failed {
          background: #fef2f2;
        }
      }

      .stat-content {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;

        .stat-label {
          font-size: 0.875rem;
          color: #64748b;
        }

        .stat-value {
          font-size: 1.875rem;
          font-weight: 700;
        }
      }
    }

    .section-card {
      background: white;
      border-radius: 12px;
      border: 1px solid #e2e8f0;
      padding: 1.5rem;
      margin-bottom: 2rem;

      .section-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 1.5rem;

        h2 {
          margin: 0;
          font-size: 1.25rem;
          font-weight: 600;
        }
      }
    }

    .jobs-list,
    .failures-list {
      display: flex;
      flex-direction: column;
      gap: 1rem;
    }

    .job-item {
      display: flex;
      // phones: progress and status go under the job id
      flex-wrap: wrap;
      align-items: center;
      gap: 1rem;
      padding: 1rem;
      border-radius: 8px;
      border: 1px solid #e2e8f0;
      cursor: pointer;
      transition: all 0.2s;

      &:hover {
        border-color: #94a3b8;
        box-shadow: 0 2px 8px rgba(0, 0, 0, 0.05);
      }

      .job-icon {
        display: flex;
        align-items: center;
        justify-content: center;
      }

      .job-info {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;
        // a 12rem basis (not 0) is what makes the row wrap when narrow
        flex: 1 1 12rem;
        min-width: 0;

        .job-type {
          font-weight: 600;
        }

        .job-id {
          font-size: 0.875rem;
          color: #64748b;
          overflow-wrap: anywhere;
        }
      }

      .job-progress {
        display: flex;
        align-items: center;
        gap: 0.5rem;
        min-width: 150px;

        .progress-bar {
          flex: 1;
          height: 8px;
          background: #e2e8f0;
          border-radius: 4px;
          overflow: hidden;

          .progress-fill {
            height: 100%;
            background: #3b82f6;
            transition: width 0.3s;
          }
        }

        .progress-text {
          font-size: 0.875rem;
          font-weight: 600;
        }
      }

      .job-status {
        padding: 0.375rem 0.75rem;
        border-radius: 6px;
        font-size: 0.875rem;
        font-weight: 500;

        &.status-running {
          background: #fef3c7;
          color: #92400e;
        }

        &.status-pending {
          background: #f3f4f6;
          color: #374151;
        }
      }
    }

    .failure-item {
      display: flex;
      align-items: flex-start;
      gap: 1rem;
      padding: 1rem;
      border-radius: 8px;
      border: 1px solid #fecaca;
      background: #fef2f2;
      cursor: pointer;
      transition: all 0.2s;

      &:hover {
        border-color: #ef4444;
      }

      .failure-icon {
        display: flex;
        align-items: center;
        justify-content: center;
        color: var(--error-color);
      }

      .failure-info {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;
        flex: 1;

        .failure-type {
          font-weight: 600;
        }

        .failure-message {
          color: #64748b;
          font-size: 0.875rem;
        }

        .failure-time {
          color: #94a3b8;
          font-size: 0.875rem;
        }
      }
    }

    .queues-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
      gap: 1rem;
    }

    .queue-card {
      padding: 1rem;
      border-radius: 8px;
      border: 1px solid #e2e8f0;

      &.warning {
        border-color: #f59e0b;
        background: #fffbeb;
      }

      .queue-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 1rem;

        .queue-name {
          font-weight: 600;
        }

        .queue-warning {
          color: #f59e0b;
        }
      }

      .queue-stats {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 1rem;

        .queue-stat {
          display: flex;
          flex-direction: column;
          gap: 0.25rem;

          .stat-label {
            font-size: 0.875rem;
            color: #64748b;
          }

          .stat-value {
            font-size: 1.5rem;
            font-weight: 700;
          }
        }
      }

      .queue-warning-message {
        margin-top: 0.75rem;
        font-size: 0.875rem;
        color: #92400e;
      }
    }

    .overview-grid {
      display: grid;
      // min(): one column narrower than 320px on phones instead of overflowing
      grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr));
      gap: 1.5rem;
      margin-bottom: 2rem;

      .section-card {
        margin-bottom: 0;
        // phones: the latest tables scroll sideways inside the card
        overflow-x: auto;
      }
    }

    .count-row {
      display: flex;
      flex-wrap: wrap;
      gap: 1.5rem;

      .count-item {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;

        .stat-label {
          font-size: 0.875rem;
          color: #64748b;
        }

        .stat-value {
          font-size: 1.5rem;
          font-weight: 700;
        }

        &.alert .stat-value {
          color: #b91c1c;
        }
      }
    }

    .hint {
      margin: 1rem 0 0 0;
      color: #64748b;
      font-size: 0.875rem;
    }

    .latest-table {
      width: 100%;
      border-collapse: collapse;

      td {
        padding: 0.625rem 0.5rem;
        border-bottom: 1px solid #f1f5f9;
        vertical-align: top;
        font-size: 0.875rem;
      }

      tr.clickable {
        cursor: pointer;

        &:hover td {
          background: #f8fafc;
        }
      }

      .muted {
        color: #64748b;
      }

      .message {
        // break-word lets the column shrink to one letter on phones
        min-width: 10rem;
        word-break: break-word;
      }

      .nowrap {
        white-space: nowrap;
      }
    }

    .job-status {
      padding: 0.25rem 0.625rem;
      border-radius: 6px;
      font-size: 0.8125rem;
      font-weight: 500;
      background: #f3f4f6;
      color: #374151;

      &.status-running {
        background: #fef3c7;
        color: #92400e;
      }

      &.status-completed {
        background: #f0fdf4;
        color: #166534;
      }

      &.status-failed,
      &.status-stalled {
        background: #fef2f2;
        color: #b91c1c;
      }
    }

    .loading-container,
    .error-container {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      padding: 4rem 2rem;
      gap: 1rem;
    }
  `,
})
export class AdminDashboardComponent {
  private adminService = inject(AdminService);
  private translate = inject(TranslateService);

  readonly indexStates: IndexState[] = ['stale', 'outdated', 'unknown', 'current'];

  error = signal<string | null>(null);
  dashboardData = signal<DashboardData | null>(null);
  health = signal<HealthStatus | null>(null);
  errors = signal<ErrorsData | null>(null);
  indexStatus = signal<IndexStatus | null>(null);
  latestJobs = signal<Job[]>([]);

  latestErrors = computed(() => {
    const errors = this.errors();
    return errors ? toTimeline(errors).slice(0, LATEST_COUNT) : [];
  });

  successRateDisplay = computed(() => {
    const rate = this.dashboardData()?.stats.success_rate;
    return rate === undefined || rate === null
      ? '-'
      : `${Math.round(rate * 100)}%`;
  });

  healthStatus = computed(() => this.health()?.overall_status ?? 'healthy');

  healthStatusIcon = computed(() => {
    switch (this.healthStatus()) {
      case 'healthy':
        return '/icons/check-circle.svg';
      case 'degraded':
        return '/icons/alert-triangle.svg';
      case 'unhealthy':
        return '/icons/x-circle.svg';
    }
  });

  constructor() {
    timer(0, REFRESH_INTERVAL_MS)
      .pipe(takeUntilDestroyed())
      .subscribe(() => this.loadData());
  }

  // Refreshes every block in place; the spinner only shows before the first load.
  loadData(): void {
    forkJoin({
      dashboard: this.adminService.getDashboard(ERROR_WINDOW_HOURS),
      health: this.adminService.getHealth(),
      errors: this.adminService.getErrors(ERROR_WINDOW_HOURS, LATEST_COUNT),
      index: this.adminService.getIndexStatus(),
      jobs: this.adminService.getJobs({ limit: LATEST_COUNT }),
    }).subscribe({
      next: ({ dashboard, health, errors, index, jobs }) => {
        this.dashboardData.set(dashboard);
        this.health.set(health);
        this.errors.set(errors);
        this.indexStatus.set(index);
        this.latestJobs.set(jobs);
        this.error.set(null);
      },
      error: () =>
        this.error.set(this.translate.instant('admin.dashboard.loadError')),
    });
  }

  getJobTypeIcon(jobType: string): string {
    switch (jobType) {
      case 'ingestion':
        return '/icons/upload.svg';
      case 'metadata_sync':
        return '/icons/refresh.svg';
      case 'content_sync':
        return '/icons/download.svg';
      case 'export':
        return '/icons/package.svg';
      default:
        return '/icons/package.svg';
    }
  }
}
