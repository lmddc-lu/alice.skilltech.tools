import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { AuthService } from '../../../../services/core/auth.service';
import {
  DashboardTab,
  DashboardTabsComponent,
} from '../dashboard-tabs/dashboard-tabs.component';

// Dark band on top of the dashboard pages: greeting and the tab links. Content projected in shows under the greeting (the
// dashboard home's empty state).
@Component({
  selector: 'app-dashboard-hero',
  imports: [TranslatePipe, DashboardTabsComponent],
  host: { style: 'display: block' },
  templateUrl: './dashboard-hero.component.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardHeroComponent {
  private authService = inject(AuthService);

  active = input.required<DashboardTab>();
  readonly userName = computed(() => this.authService.userInfo()?.name ?? '');

  constructor() {
    this.authService.getUserInfo().pipe(takeUntilDestroyed()).subscribe();
  }
}
