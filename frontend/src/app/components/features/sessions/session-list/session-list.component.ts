import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  linkedSignal,
  signal,
} from '@angular/core';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';
import { PluralKeyPipe } from '../../../../core/plural-key.pipe';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { SessionService } from '../../../../services/sessions/session.service';
import { ChatbotService } from '../../../../services/chatbot/chatbot.service';
import { toSignal } from '@angular/core/rxjs-interop';
import { catchError, map, of } from 'rxjs';
import { SupervisedSessionSummary } from '../../../../interfaces/session-i';
import { nowSignal } from '../../../../core/clock';
import { personaAvatarUrl } from '../../../../core/persona-avatar';
import { PaginationComponent } from '../../../shared/components/pagination/pagination.component';
import {
  CLOCK_TICK_MS,
  CLOSING_SOON_MS,
  LIST_POLL_MS,
  PAST_FILTERS_FROM,
  PAST_PAGE_SIZE,
} from '../sessions.constants';
import { elapsedFraction, isSameLocalDay, minutesUntil } from '../session-format';

// The "Sessions" dashboard tab: a side menu switches between the live sessions
// (wide rows) and a searchable table of past ones. The list refreshes while
// anything is live so counters stay current.
@Component({
  selector: 'app-session-list',
  imports: [TranslatePipe, RouterLink, LocalizedDatePipe, PluralKeyPipe, PaginationComponent],
  host: {
    '(document:visibilitychange)': 'refreshWhenVisible()',
  },
  template: `
    <div class="sessions-list">
      <div class="sessions-list-header">
        <div class="sessions-list-titles">
          <h2>{{ 'sessions.title' | translate }}</h2>
          <p class="sessions-intro">{{ 'sessions.intro' | translate }}</p>
        </div>
        <button class="btn btn-primary" type="button" [routerLink]="['/sessions/new']">
          {{ 'sessions.start' | translate }}
          <img src="/icons/plus.svg" alt="" width="16" height="16" aria-hidden="true" />
        </button>
      </div>

      @if (loading()) {
      <div class="loading-container">
        <div class="loading-spinner"></div>
      </div>
      } @else if (error() && !loaded()) {
      <p class="form-error" role="alert">{{ error() | translate }}</p>
      } @else {
      <!-- a failed refresh keeps the last list visible under the error -->
      @if (error()) {
      <p class="form-error" role="alert">{{ error() | translate }}</p>
      }
      <div class="sessions-body">
      <nav class="sessions-nav" [attr.aria-label]="'sessions.title' | translate">
        @for (entry of navEntries; track entry.id) {
        @let count = entry.id === 'live' ? live().length : past().length;
        <button
          type="button"
          class="rail-item"
          [class.active]="view() === entry.id"
          [attr.aria-current]="view() === entry.id ? 'true' : null"
          (click)="view.set(entry.id)"
        >
          <span
            class="rail-icon"
            [style.--rail-icon]="'url(/icons/' + entry.icon + '.svg)'"
            aria-hidden="true"
          ></span>
          <span class="rail-label">{{ entry.label | translate }}</span>
          @if (entry.id === 'live' && count > 0) {
          @let liveText = 'sessions.liveNow' | pluralKey : count | translate : { count: count };
          <span class="rail-live-dot" role="img" [title]="liveText" [attr.aria-label]="liveText"></span>
          }
          <span class="rail-count">{{ count }}</span>
        </button>
        }
      </nav>

      <section class="sessions-section" [class.is-active]="view() === 'live'">
        <h3>{{ 'sessions.live' | translate }}</h3>
        @if (live().length === 0) {
        @if (hasChatbots() === false) {
        <!-- a session needs a chatbot: point to that first -->
        <div class="sessions-empty-state">
          <span class="sessions-empty-icon bot" aria-hidden="true"></span>
          <p class="sessions-empty-title">{{ 'sessions.noChatbotTitle' | translate }}</p>
          <p class="sessions-empty-text">{{ 'sessions.noChatbotHint' | translate }}</p>
          <a class="btn btn-primary" [routerLink]="['/chatbots/new']">
            {{ 'sessions.create.createChatbot' | translate }}
            <img src="/icons/plus.svg" alt="" width="16" height="16" aria-hidden="true" />
          </a>
        </div>
        } @else {
        <div class="sessions-empty-state">
          <span class="sessions-empty-icon" aria-hidden="true"></span>
          <p class="sessions-empty-title">{{ 'sessions.emptyLive' | translate }}</p>
          <p class="sessions-empty-text">{{ 'sessions.emptyLiveHint' | translate }}</p>
          <button class="btn btn-primary" type="button" [routerLink]="['/sessions/new']">
            {{ 'sessions.start' | translate }}
            <img src="/icons/plus.svg" alt="" width="16" height="16" aria-hidden="true" />
          </button>
        </div>
        }
        } @else {
        <div class="sessions-live-list">
          @for (s of live(); track s.id) {
          <article class="session-live-card" [class.ending-soon]="endingSoon(s)">
            <div class="session-live-head">
              <img class="session-avatar" [src]="avatarUrl(s)" alt="" />
              <div class="session-live-titles">
                <h4>{{ s.title }}</h4>
                <p class="session-card-meta">{{ s.chatbot_name }}</p>
              </div>
              <button class="btn btn-secondary" type="button" [routerLink]="['/sessions', s.id]">
                {{ 'sessions.card.open' | translate }}
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M5 12h14M12 5l7 7-7 7" />
                </svg>
              </button>
            </div>

            <!-- start time, time left, end time over the bar -->
            <div class="session-live-progress">
              <div class="session-live-times">
                <time [attr.datetime]="s.created_at">{{ s.created_at | localizedDate : dateFormat(s.created_at) }}</time>
                <strong>{{ 'sessions.card.remaining' | translate : { minutes: minutesLeft(s) } }}</strong>
                <time [attr.datetime]="s.ends_at">{{ s.ends_at | localizedDate : dateFormat(s.ends_at) }}</time>
              </div>
              <div class="session-progress-bar" aria-hidden="true">
                <span [style.width.%]="progress(s)"></span>
              </div>
            </div>

            <div class="session-live-stats">
              <p class="session-live-joined">
                <strong>{{ s.bound_room_count }} / {{ s.room_count }}</strong>
                {{ 'sessions.card.joined' | pluralKey : s.room_count | translate }}
              </p>
              @if (s.flagged_room_count > 0) {
              <a class="session-live-alerts" [routerLink]="['/sessions', s.id]" fragment="watchlist">
                <span class="warning-mask-icon" aria-hidden="true"></span>
                {{ 'sessions.card.alerts' | pluralKey : s.flagged_room_count | translate : { count: s.flagged_room_count } }}
              </a>
              }
            </div>
          </article>
          }
        </div>
        }
      </section>

      <section class="sessions-section" [class.is-active]="view() === 'past'">
        <div class="sessions-section-header">
          <h3>{{ 'sessions.past' | translate }}</h3>
          @if (past().length >= FILTERS_FROM) {
          <div class="sessions-filters">
            <div class="sessions-search">
              <img src="/icons/search.svg" alt="" width="15" height="15" aria-hidden="true" />
              <input
                type="search"
                [placeholder]="'sessions.search' | translate"
                [value]="query()"
                (input)="query.set($any($event.target).value)"
                [attr.aria-label]="'sessions.search' | translate"
              />
            </div>
            <select
              class="form-input sessions-chatbot-filter"
              [value]="chatbotFilter()"
              (change)="chatbotFilter.set($any($event.target).value)"
              [attr.aria-label]="'sessions.table.chatbot' | translate"
            >
              <option value="">{{ 'sessions.allChatbots' | translate }}</option>
              @for (name of chatbotNames(); track name) {
              <option [value]="name">{{ name }}</option>
              }
            </select>
          </div>
          }
        </div>
        @if (past().length === 0) {
        <div class="sessions-empty-state">
          <span class="sessions-empty-icon past" aria-hidden="true"></span>
          <p class="sessions-empty-title">{{ 'sessions.emptyPast' | translate }}</p>
          <p class="sessions-empty-text">{{ 'sessions.emptyPastHint' | translate }}</p>
        </div>
        } @else if (filteredPast().length === 0) {
        <p class="sessions-empty">{{ 'sessions.noResults' | translate }}</p>
        } @else {
        <div class="sessions-table-wrap">
          <table class="sessions-table">
            <thead>
              <tr>
                <th scope="col">{{ 'sessions.table.session' | translate }}</th>
                <th scope="col">{{ 'sessions.table.date' | translate }}</th>
                <th scope="col">{{ 'sessions.table.rooms' | translate }}</th>
                <th scope="col">{{ 'sessions.table.flags' | translate }}</th>
                <th scope="col"></th>
              </tr>
            </thead>
            <tbody>
              <!-- the whole row opens the summary; the title link keeps it
                   reachable from the keyboard -->
              @for (s of pagedPast(); track s.id) {
              <tr class="sessions-table-row" (click)="openSummary(s)">
                <td class="sessions-table-title">
                  <div class="sessions-table-title-inner">
                    <img class="session-avatar small" [src]="avatarUrl(s)" alt="" />
                    <div class="sessions-table-title-text">
                      <a [routerLink]="['/sessions', s.id]" [title]="s.title" (click)="$event.stopPropagation()">{{ s.title }}</a>
                      <span class="sessions-table-sub" [title]="s.chatbot_name">{{ s.chatbot_name }}</span>
                    </div>
                  </div>
                </td>
                <td>
                  <span class="sessions-table-day">{{ s.created_at | localizedDate : (dayFormatKey(s.created_at) | translate) }}</span>
                  <span class="sessions-table-sub">
                    {{ s.created_at | localizedDate : 'shortTime' }} ·
                    {{ 'sessions.table.duration' | translate : { minutes: durationMinutes(s) } }}
                  </span>
                </td>
                <td class="sessions-table-count">{{ s.bound_room_count }} / {{ s.room_count }}</td>
                <td>
                  @if (s.flagged_room_count > 0) {
                  <span class="has-flags">
                    <span class="warning-mask-icon" aria-hidden="true"></span>
                    {{ s.flagged_room_count }}
                  </span>
                  } @else {
                  <span class="sessions-table-none" [attr.aria-label]="'sessions.table.noFlags' | translate">—</span>
                  }
                </td>
                <td class="sessions-table-actions">
                  <button
                    class="btn btn-secondary btn-sm"
                    type="button"
                    [routerLink]="['/sessions/new']"
                    [queryParams]="{ from: s.id }"
                    [title]="'sessions.card.rerunHint' | translate"
                    (click)="$event.stopPropagation()"
                  >
                    {{ 'sessions.card.rerun' | translate }}
                    <img src="/icons/refresh2.svg" alt="" width="14" height="14" aria-hidden="true" />
                  </button>
                </td>
              </tr>
              }
            </tbody>
          </table>
        </div>
        @if (totalPages() > 1) {
        <app-pagination [(currentPage)]="currentPage" [totalPages]="totalPages()" />
        }
        }
      </section>
      </div>
      }
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SessionListComponent {
  private sessionService = inject(SessionService);
  private chatbotService = inject(ChatbotService);
  // null until known; false turns the live empty state into "create a chatbot first"
  hasChatbots = toSignal(
    this.chatbotService.getChatbots().pipe(
      map((chatbots) => chatbots.length > 0),
      catchError((err) => {
        console.error('Error loading chatbots for the sessions list:', err);
        return of(null);
      })
    ),
    { initialValue: null }
  );
  private router = inject(Router);
  private route = inject(ActivatedRoute);

  sessions = signal<SupervisedSessionSummary[]>([]);
  loading = signal(true);
  // true once a list arrived; later failures then keep it on screen
  loaded = signal(false);
  error = signal<string | null>(null);
  now = nowSignal(CLOCK_TICK_MS);

  // Past sessions filters: title search and chatbot name ('' = every chatbot).
  // Shown only from a few sessions on: with two or three they are noise.
  readonly FILTERS_FROM = PAST_FILTERS_FROM;
  query = signal('');
  chatbotFilter = signal('');

  live = computed(() => this.sessions().filter((s) => s.status === 'active'));
  past = computed(() => this.sessions().filter((s) => s.status === 'ended'));

  // Side menu (wide screens): one section at a time. Opens on the view asked
  // in ?view= (the back link of a session page), else on the live sessions
  // when there are some, else on the past ones. The choice holds across the
  // list refreshes, until a first session starts or the last ends.
  readonly navEntries = [
    { id: 'live', label: 'sessions.live', icon: 'radio' },
    { id: 'past', label: 'sessions.past', icon: 'history' },
  ] as const;
  private hasLive = computed(() => this.live().length > 0);
  view = linkedSignal<boolean, 'live' | 'past'>({
    source: this.hasLive,
    computation: (hasLive, previous) => {
      const asked = this.route.snapshot.queryParamMap.get('view');
      if (!previous && (asked === 'live' || asked === 'past')) return asked;
      return hasLive ? 'live' : 'past';
    },
  });

  chatbotNames = computed(() =>
    [...new Set(this.past().map((s) => s.chatbot_name))].sort((a, b) => a.localeCompare(b))
  );

  filteredPast = computed(() => {
    const query = this.query().trim().toLocaleLowerCase();
    const chatbot = this.chatbotFilter();
    return this.past().filter(
      (s) =>
        (chatbot === '' || s.chatbot_name === chatbot) &&
        s.title.toLocaleLowerCase().includes(query)
    );
  });

  // Past sessions page by page, like the other dashboard tabs. Back to the
  // first page when a filter changes, so the current page always exists.
  currentPage = linkedSignal({
    source: () => [this.query(), this.chatbotFilter()],
    computation: () => 1,
  });
  totalPages = computed(() => Math.ceil(this.filteredPast().length / PAST_PAGE_SIZE));
  pagedPast = computed(() => {
    const start = (this.currentPage() - 1) * PAST_PAGE_SIZE;
    return this.filteredPast().slice(start, start + PAST_PAGE_SIZE);
  });

  // "11 nov." this year, "11 nov. 2025" before.
  dayFormatKey(iso: string): string {
    return new Date(iso).getFullYear() === new Date().getFullYear()
      ? 'sessions.table.dayFormat'
      : 'sessions.table.dayYearFormat';
  }

  // A live session almost always runs today: the time alone names it.
  dateFormat(iso: string): 'shortTime' | 'short' {
    return isSameLocalDay(iso, new Date()) ? 'shortTime' : 'short';
  }

  progress(session: SupervisedSessionSummary): number {
    return elapsedFraction(session.created_at, session.ends_at, this.now()) * 100;
  }

  minutesLeft(session: SupervisedSessionSummary): number {
    return minutesUntil(session.ends_at, this.now());
  }

  // last minutes: the time bar turns orange so the teacher can wrap up
  endingSoon(session: SupervisedSessionSummary): boolean {
    return new Date(session.ends_at).getTime() - this.now() <= CLOSING_SOON_MS;
  }

  // The chatbot's avatar, else its persona's; a deleted chatbot gets the
  // default assistant one.
  avatarUrl(session: SupervisedSessionSummary): string {
    return session.chatbot_avatar_url ?? personaAvatarUrl(session.chatbot_persona_type ?? 'assistant');
  }

  // How long the session ran: until it was closed, or its planned end.
  durationMinutes(session: SupervisedSessionSummary): number {
    const end = new Date(session.ended_at ?? session.ends_at).getTime();
    return Math.max(0, Math.round((end - new Date(session.created_at).getTime()) / 60000));
  }

  openSummary(session: SupervisedSessionSummary): void {
    this.router.navigate(['/sessions', session.id]);
  }

  // Coming back to the tab shows the current list, live or not (a session
  // may have been started or ended elsewhere meanwhile).
  refreshWhenVisible(): void {
    if (document.visibilityState === 'visible') this.load();
  }

  constructor() {
    this.load();
    effect((onCleanup) => {
      if (this.live().length === 0) return;
      const handle = setInterval(() => this.load(), LIST_POLL_MS);
      onCleanup(() => clearInterval(handle));
    });
  }

  private load(): void {
    this.sessionService.list().subscribe({
      next: (sessions) => {
        this.sessions.set(sessions);
        this.loaded.set(true);
        this.error.set(null);
        this.loading.set(false);
      },
      error: (err) => {
        console.error('Error loading sessions:', err);
        this.error.set('sessions.errors.loadFailed');
        this.loading.set(false);
      },
    });
  }
}
