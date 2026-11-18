import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';

export type DashboardTab = 'chatbots' | 'library' | 'sessions';

// Links between the dashboard tabs (chatbots, library, sessions), at the
// bottom of the dashboard hero.
@Component({
  selector: 'app-dashboard-tabs',
  imports: [TranslatePipe, RouterLink],
  templateUrl: './dashboard-tabs.component.html',
  styleUrl: './dashboard-tabs.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardTabsComponent {
  active = input.required<DashboardTab>();
}
