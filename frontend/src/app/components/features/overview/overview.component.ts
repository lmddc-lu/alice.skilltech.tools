import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { ChatbotListComponent } from '../../shared/components/chatbot-list/chatbot-list.component';
import { RouterLink } from '@angular/router';
import { AuthService } from '../../../services/core/auth.service';
import { ChatbotService } from '../../../services/chatbot/chatbot.service';

// Dashboard tabs; the active one comes from the route's `tab` data.
export type { DashboardTab };

@Component({
  selector: 'app-overview',
  imports: [TranslatePipe, ChatbotListComponent, RouterLink],
  templateUrl: './overview.component.html',
  styleUrl: './overview.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class OverviewComponent {
  private authService = inject(AuthService);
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
    this.authService.getUserInfo().pipe(takeUntilDestroyed()).subscribe();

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
