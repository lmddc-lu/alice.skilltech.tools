import { ChangeDetectionStrategy, Component } from '@angular/core';
import { RouterLink, RouterLinkActive } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';

// Tab bar shared by the admin pages.
@Component({
  selector: 'app-admin-nav',
  imports: [RouterLink, RouterLinkActive, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <nav class="admin-nav">
      <a
        routerLink="/admin"
        routerLinkActive="active"
        [routerLinkActiveOptions]="{ exact: true }"
        >{{ 'admin.nav.dashboard' | translate }}</a
      >
      <a routerLink="/admin/jobs" routerLinkActive="active">{{
        'admin.nav.jobs' | translate
      }}</a>
      <a routerLink="/admin/errors" routerLinkActive="active">{{
        'admin.nav.errors' | translate
      }}</a>
      <a routerLink="/admin/index-migration" routerLinkActive="active">{{
        'admin.nav.index' | translate
      }}</a>
      <a routerLink="/admin/schedules" routerLinkActive="active">{{
        'admin.nav.schedules' | translate
      }}</a>
      <a class="back" routerLink="/chatbots">{{
        'admin.nav.backToApp' | translate
      }}</a>
    </nav>
  `,
  styles: `
    .admin-nav {
      display: flex;
      flex-wrap: wrap;
      gap: 0.25rem;
      margin-bottom: 1.5rem;
      border-bottom: 1px solid #e2e8f0;

      a {
        padding: 0.625rem 1rem;
        color: #64748b;
        font-weight: 500;
        text-decoration: none;
        border-bottom: 2px solid transparent;
        margin-bottom: -1px;

        &:hover {
          color: #0f172a;
        }

        &.active {
          color: #0f172a;
          border-bottom-color: #3b82f6;
        }

        &.back {
          margin-left: auto;
        }
      }
    }
  `,
})
export class AdminNavComponent {}
