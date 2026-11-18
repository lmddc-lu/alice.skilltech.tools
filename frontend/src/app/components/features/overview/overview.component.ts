import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { map } from 'rxjs';
import { ChatbotListComponent } from '../../shared/components/chatbot-list/chatbot-list.component';
import { LibraryBrowserComponent } from '../../shared/components/library-browser/library-browser.component';
import { SessionListComponent } from '../sessions/session-list/session-list.component';
import { DashboardTab } from '../../shared/components/dashboard-tabs/dashboard-tabs.component';
import { DashboardHeroComponent } from '../../shared/components/dashboard-hero/dashboard-hero.component';
import { ChatbotService } from '../../../services/chatbot/chatbot.service';

// Dashboard tabs; the active one comes from the route's `tab` data.
export type { DashboardTab };

@Component({
  selector: 'app-overview',
  imports: [
    TranslatePipe,
    RouterLink,
    ChatbotListComponent,
    LibraryBrowserComponent,
    SessionListComponent,
    DashboardHeroComponent,
  ],
  templateUrl: './overview.component.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class OverviewComponent {
  private chatbotService = inject(ChatbotService);
  private route = inject(ActivatedRoute);

  readonly activeTab = toSignal(
    this.route.data.pipe(map((data) => data['tab'] as DashboardTab)),
    { requireSync: true }
  );

  readonly loadingChatbots = signal(true);
  readonly chatbotsCount = signal(0);
  readonly chatbotsError = signal(false);

  // A failed load is not an empty list, so the empty state stays hidden.
  readonly showEmptyState = computed(
    () =>
      !this.loadingChatbots() &&
      !this.chatbotsError() &&
      this.chatbotsCount() === 0
  );

  constructor() {
    this.chatbotService
      .getChatbots()
      .pipe(takeUntilDestroyed())
      .subscribe({
        next: (chatbots) => {
          this.chatbotsCount.set(chatbots.length);
          this.loadingChatbots.set(false);
        },
        error: (err) => {
          console.error('Error loading chatbots:', err);
          this.chatbotsError.set(true);
          this.loadingChatbots.set(false);
        },
      });
  }
}
