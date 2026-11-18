import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  OnInit,
  Renderer2,
  computed,
  effect,
  inject,
  linkedSignal,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  CdkDrag,
  CdkDragDrop,
  CdkDragHandle,
  CdkDropList,
  CdkDropListGroup,
  moveItemInArray,
} from '@angular/cdk/drag-drop';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { ChatbotI, ChatbotStatus } from '../../../../interfaces/chatbot-i';
import { RouterLink } from '@angular/router';
import { ChatbotService } from '../../../../services/chatbot/chatbot.service';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';
import { PaginationComponent } from '../pagination/pagination.component';
import { mediaQuerySignal } from '../../../../core/media-query';
import { personaAvatarUrl } from '../../../../core/persona-avatar';
import { PluralKeyPipe } from '../../../../core/plural-key.pipe';
import { RelativeTimePipe } from '../../../../core/relative-time.pipe';
import { nowSignal } from '../../../../core/clock';

@Component({
  selector: 'app-chatbot-list',
  imports: [
    TranslatePipe,
    RouterLink,
    LocalizedDatePipe,
    PaginationComponent,
    PluralKeyPipe,
    RelativeTimePipe,
    CdkDropList,
    CdkDropListGroup,
    CdkDrag,
    CdkDragHandle,
  ],
  templateUrl: './chatbot-list.component.html',
  styleUrl: './chatbot-list.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChatbotListComponent implements OnInit {
  // Non-zero source counts of a chatbot, as pluralized translation keys.
  sourceCounts(chatbot: ChatbotI): { key: string; value: number }[] {
    return [
      { key: 'chatbots.sourceCount.files', value: chatbot.file_count },
      { key: 'chatbots.sourceCount.courses', value: chatbot.course_count },
      { key: 'chatbots.sourceCount.urls', value: chatbot.url_count },
    ].filter((count) => count.value > 0);
  }

  private chatbotService = inject(ChatbotService);
  private renderer = inject(Renderer2);
  private translate = inject(TranslateService);
  private destroyRef = inject(DestroyRef);

  readonly ChatbotStatus = ChatbotStatus;
  readonly personaAvatarUrl = personaAvatarUrl;

  private static readonly POLL_INTERVAL_MS = 10_000;

  // Chatbots per page, sized so a page fits the screen without scrolling.
  // The mobile query matches the breakpoint where the grid becomes one column.
  private static readonly PAGE_SIZE = 6;
  private static readonly MOBILE_PAGE_SIZE = 3;
  private static readonly MOBILE_QUERY = '(max-width: 768px)';

  chatbots = signal<ChatbotI[]>([]);
  loading = signal(true);
  error = signal<string | null>(null);

  private isMobile = mediaQuerySignal(ChatbotListComponent.MOBILE_QUERY);

  // moves the "x min ago" labels on while the page stays open
  readonly now = nowSignal(60_000);

  // search box, matched against name and description (case-insensitive)
  searchQuery = signal('');
  private normalizedQuery = computed(() =>
    this.searchQuery().trim().toLowerCase()
  );

  filteredChatbots = computed(() => {
    const query = this.normalizedQuery();
    if (!query) return this.chatbots();
    return this.chatbots().filter(
      (cb) =>
        cb.name.toLowerCase().includes(query) ||
        (cb.description ?? '').toLowerCase().includes(query)
    );
  });

  pageSize = computed(() =>
    this.isMobile()
      ? ChatbotListComponent.MOBILE_PAGE_SIZE
      : ChatbotListComponent.PAGE_SIZE
  );

  // The search only shows once the list spans several pages.
  showSearch = computed(() => this.chatbots().length > this.pageSize());

  // Back to the first page whenever the page size or the search changes, so
  // the current page always exists.
  currentPage = linkedSignal({
    source: () => [this.pageSize(), this.normalizedQuery()],
    computation: () => 1,
  });

  totalPages = computed(() =>
    Math.ceil(this.filteredChatbots().length / this.pageSize())
  );

  pagedChatbots = computed(() => {
    const start = (this.currentPage() - 1) * this.pageSize();
    return this.filteredChatbots().slice(start, start + this.pageSize());
  });

  isEmpty = computed(
    () => !this.loading() && this.chatbots().length === 0
  );

  // Dragging reorders the whole list, so it is off while a search filters it.
  canReorder = computed(
    () => !this.normalizedQuery() && this.chatbots().length > 1
  );

  // True from the start of a drag until its order is saved; polling leaves
  // the list alone meanwhile, so a refresh cannot undo the move.
  reordering = signal(false);
  // True while a card is held; shows the previous/next page drop zones.
  dragging = signal(false);
  reorderFailed = signal(false);

  hasProcessing = computed(() =>
    this.chatbots().some((cb) => cb.status === ChatbotStatus.PROCESSING)
  );

  constructor() {
    effect((onCleanup) => {
      if (this.isEmpty()) {
        this.renderer.addClass(document.body, 'no-chatbots');
      } else {
        this.renderer.removeClass(document.body, 'no-chatbots');
      }
      onCleanup(() =>
        this.renderer.removeClass(document.body, 'no-chatbots')
      );
    });

    effect((onCleanup) => {
      if (!this.hasProcessing()) return;
      const id = setInterval(
        () => this.refreshChatbots(),
        ChatbotListComponent.POLL_INTERVAL_MS
      );
      onCleanup(() => clearInterval(id));
    });
  }

  ngOnInit(): void {
    this.loadChatbots();
  }

  private loadChatbots(): void {
    this.chatbotService
      .getChatbots()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (chatbots: ChatbotI[]) => {
          this.chatbots.set(chatbots);
          this.loading.set(false);
        },
        error: (err) => {
          this.error.set(this.translate.instant('chatbots.loadError'));
          this.loading.set(false);
          console.error('Error loading chatbots:', err);
        },
      });
  }

  private refreshChatbots(): void {
    this.chatbotService.getChatbots().subscribe({
      next: (chatbots: ChatbotI[]) => {
        if (!this.reordering()) this.chatbots.set(chatbots);
      },
      error: (err) => console.error('Error polling chatbot status:', err),
    });
  }

  private pageStart(): number {
    return (this.currentPage() - 1) * this.pageSize();
  }

  // Drop within the grid. The drop indexes count from the top of the page.
  onDrop(event: CdkDragDrop<ChatbotI[]>): void {
    if (event.previousIndex === event.currentIndex) {
      this.reordering.set(false);
      return;
    }
    this.moveAndSave(
      this.pageStart() + event.previousIndex,
      this.pageStart() + event.currentIndex
    );
  }

  // Drop on the previous page zone: the card becomes the last one of the
  // previous page, and that page is shown.
  onDropOnPreviousPage(event: CdkDragDrop<ChatbotI[]>): void {
    const pageStart = this.pageStart();
    this.moveAndSave(pageStart + event.previousIndex, pageStart - 1);
    this.currentPage.update((page) => page - 1);
  }

  // Drop on the next page zone: the card becomes the first one of the next
  // page, and that page is shown.
  onDropOnNextPage(event: CdkDragDrop<ChatbotI[]>): void {
    const pageStart = this.pageStart();
    this.moveAndSave(
      pageStart + event.previousIndex,
      pageStart + this.pageSize()
    );
    this.currentPage.update((page) => page + 1);
  }

  // Moves a card between two indexes of the whole list, then saves the new
  // order. On failure the saved order is loaded back.
  private moveAndSave(fromIndex: number, toIndex: number): void {
    const reordered = [...this.chatbots()];
    moveItemInArray(reordered, fromIndex, toIndex);
    this.chatbots.set(reordered);
    this.reorderFailed.set(false);
    this.chatbotService
      .setChatbotOrder(reordered.map((cb) => cb.id))
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => this.reordering.set(false),
        error: (err) => {
          console.error('Error saving chatbot order:', err);
          this.reorderFailed.set(true);
          this.reordering.set(false);
          this.refreshChatbots();
        },
      });
  }
}
