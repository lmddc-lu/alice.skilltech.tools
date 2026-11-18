import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';
import { personaAvatarUrl } from '../../../../core/persona-avatar';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { toSignal } from '@angular/core/rxjs-interop';
import { map } from 'rxjs';
import { DashboardHeroComponent } from '../../../shared/components/dashboard-hero/dashboard-hero.component';
import { TranslatePipe } from '@ngx-translate/core';
import { Menu, MenuContent, MenuItem, MenuTrigger } from '@angular/aria/menu';
import { SessionService } from '../../../../services/sessions/session.service';
import {
  RoomOut,
  SESSION_EVENT_NAMES,
  SessionEvent,
  SupervisedSessionDetail,
} from '../../../../interfaces/session-i';
import { connectEventSource, parseTaggedEvent } from '../../../../core/event-source';
import { nowSignal } from '../../../../core/clock';
import { CLOCK_TICK_MS, CLOSING_SOON_MS, IDLE_AFTER_MS, SSE_RETRY_MS, SSE_WATCHDOG_MS } from '../sessions.constants';
import {
  elapsedFraction,
  minutesUntil,
  roomDisplayState,
} from '../session-format';
import { RoomCardComponent } from '../room-card/room-card.component';
import { RoomRailComponent } from '../room-rail/room-rail.component';
import { RoomChatComponent } from '../room-chat/room-chat.component';
import { RoomLinksPanelComponent } from '../room-links-panel/room-links-panel.component';
import { SessionSettingsDialogComponent } from '../session-settings-dialog/session-settings-dialog.component';
import { SessionSummaryComponent } from '../session-summary/session-summary.component';
import { ConfirmDialogComponent } from '../../../shared/components/confirm-dialog/confirm-dialog.component';

const SEVERITY_RANK = { low: 0, medium: 1, high: 2 } as const;

// Sequence number of the student's newest message, 0 before any.
const studentSeq = (room: RoomOut) => room.last_student_message?.seq ?? 0;

// The room whose undismissed flag is the most recent, if any.
function newestFlagged(rooms: RoomOut[]): RoomOut | null {
  return rooms
    .filter((r) => r.flag_count > 0 && r.latest_flag)
    .reduce<RoomOut | null>(
      (best, r) => (!best || Date.parse(r.latest_flag!.created_at) > Date.parse(best.latest_flag!.created_at) ? r : best),
      null
    );
}

// The later of two instants, either possibly missing.
function latestIso(current: string | null, incoming: string): string {
  return current !== null && Date.parse(current) > Date.parse(incoming) ? current : incoming;
}


// Live view of one session: rooms to check first, then every room as a tile,
// filterable by state and searchable by name, kept current over the session
// event stream. Once the session has ended the same route shows the record
// (summaries), so a bookmarked link keeps working.
@Component({
  selector: 'app-session-dashboard',
  imports: [
    TranslatePipe,
    RouterLink,
    LocalizedDatePipe,
    RoomCardComponent,
    RoomRailComponent,
    RoomChatComponent,
    RoomLinksPanelComponent,
    SessionSettingsDialogComponent,
    SessionSummaryComponent,
    ConfirmDialogComponent,
    DashboardHeroComponent,
    Menu,
    MenuContent,
    MenuItem,
    MenuTrigger,
  ],
  template: `
    <app-dashboard-hero active="sessions" />
    <!-- the live view is a work screen: it widens; the ended summary stays narrow -->
    <div class="page-container session-dashboard" [class.is-live]="session()?.status === 'active'">

      @if (session(); as s) {
      <!-- back to the list, on the view this session belongs to -->
      <a
        class="btn btn-secondary btn-sm session-back"
        [routerLink]="['/sessions']"
        [queryParams]="{ view: s.status === 'active' ? 'live' : 'past' }"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M19 12H5M12 19l-7-7 7-7" />
        </svg>
        {{ (s.status === 'active' ? 'sessions.backLive' : 'sessions.backPast') | translate }}
      </a>

      <header class="session-dashboard-header">
        <div class="session-dashboard-identity">
          <img class="session-avatar large" [src]="avatarUrl(s)" alt="" />
          <div class="session-dashboard-heading">
            <div class="session-dashboard-title-row">
              @if (s.status === 'active') {
              <span class="session-live-dot" role="img" [attr.aria-label]="'sessions.status.active' | translate"></span>
              }
              <h1>{{ s.title }}</h1>
            </div>

            <div class="session-dashboard-meta">
              @if (s.status === 'active') {
              <span class="session-card-meta">{{ s.chatbot_name }}</span>
              <!-- stream state, only when the stream is not up -->
              @if (events.status() !== 'open') {
              <span class="session-connection" [attr.data-connection]="events.status()" role="status">
                {{ 'sessions.connection.' + events.status() | translate }}
              </span>
              }
              } @else {
              <!-- "Assistant Histoire 1ère · 11 nov. · 08:59 – 09:59" -->
              <span class="session-card-meta">
                {{ s.chatbot_name }} ·
                {{ s.created_at | localizedDate : ('sessions.table.dayFormat' | translate) }} ·
                {{ s.created_at | localizedDate : 'shortTime' }} – {{ (s.ended_at ?? s.ends_at) | localizedDate : 'shortTime' }}
              </span>
              }
          </div>
          </div>
        </div>

        @if (s.status === 'active') {
        <div class="session-dashboard-actions">
          <button class="btn btn-primary" type="button" (click)="showLinks.set(true)">
            {{ 'sessions.dashboard.links' | translate }}
            <img src="/icons/qr.svg" alt="" width="16" height="16" aria-hidden="true" />
          </button>
          <button class="btn btn-secondary session-end-trigger" type="button" (click)="confirmEnd.set(true)">
            {{ 'sessions.dashboard.endSession' | translate }}
          </button>
          <!-- always there: it holds the welcome settings at least -->
          <div class="session-more-menu">
            <button
              class="btn btn-secondary session-more-trigger"
              type="button"
              ngMenuTrigger
              [menu]="moreMenu"
              [attr.aria-label]="'sessions.dashboard.moreActions' | translate"
              [title]="'sessions.dashboard.moreActions' | translate"
            >
              <span aria-hidden="true">⋯</span>
            </button>
            <div class="room-card-menu-list" ngMenu #moreMenu="ngMenu" (itemSelected)="onMoreItem($event)">
              <ng-template ngMenuContent>
                @if (anyOpen()) {
                <div ngMenuItem value="pauseAll" class="has-icon">
                  <img src="/icons/pause.svg" alt="" width="14" height="14" aria-hidden="true" />
                  {{ 'sessions.dashboard.pauseAll' | translate }}
                </div>
                }
                @if (anyPaused()) {
                <div ngMenuItem value="resumeAll" class="has-icon">
                  <img src="/icons/play.svg" alt="" width="14" height="14" aria-hidden="true" />
                  {{ 'sessions.dashboard.resumeAll' | translate }}
                </div>
                }
                @if (anyOpen() || anyPaused()) {
                <hr class="room-card-menu-separator" />
                }
                <div ngMenuItem value="editWelcome">{{ 'sessions.dashboard.editWelcome' | translate }}</div>
              </ng-template>
            </div>
          </div>
        </div>
        } @else {
        <div class="session-dashboard-actions">
          <button
            class="btn btn-secondary"
            type="button"
            [title]="'sessions.summary.exportPdf' | translate"
            [attr.aria-label]="'sessions.summary.exportPdf' | translate"
            (click)="print()"
          >
            PDF
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3" />
            </svg>
          </button>
          <button
            class="btn btn-primary"
            type="button"
            [routerLink]="['/sessions/new']"
            [queryParams]="{ from: s.id }"
            [title]="'sessions.card.rerunHint' | translate"
          >
            {{ 'sessions.card.rerun' | translate }}
            <img src="/icons/refresh2.svg" alt="" width="16" height="16" aria-hidden="true" />
          </button>
        </div>
        }
      </header>

      @if (s.status === 'active') {
      <div class="session-dashboard-progress" [class.ending-soon]="endingSoon()">
        <div class="session-dashboard-times">
          <time [attr.datetime]="s.created_at">{{ s.created_at | localizedDate : 'shortTime' }}</time>
          <strong>{{ 'sessions.card.remaining' | translate : { minutes: minutesLeft() } }}</strong>
          <time [attr.datetime]="s.ends_at">{{ s.ends_at | localizedDate : 'shortTime' }}</time>
        </div>
        <div class="session-progress-bar" aria-hidden="true">
          <span [style.width.%]="progress()"></span>
        </div>
      </div>

      @if (actionError()) {
      <p class="form-error" role="alert">{{ actionError() | translate }}</p>
      }

      <!-- every room on the left; the overview or one room's chat on the right -->
      <div class="session-live-pane">
        <app-room-rail
          [rooms]="sortedRooms()"
          [now]="now()"
          [selectedId]="selectedRoom()?.id ?? null"
          [unreadIds]="unreadIds()"
          [(query)]="roomQuery"
          (selected)="selectRoom($event)"
        />
        <div class="session-live-main">
          @if (selectedRoom(); as room) {
          <app-room-chat
            [session]="s"
            [room]="room"
            [now]="now()"
            (action)="roomAction($event, room.id)"
            (roomUpdated)="mergeRoom($event)"
          />
          } @else {
          <div class="session-room-toolbar">
            <div class="session-room-tools">
              <label class="session-toggle">
                <input
                  type="checkbox"
                  role="switch"
                  [checked]="showLastMessages()"
                  (change)="showLastMessages.set($any($event.target).checked)"
                />
                <span class="session-toggle-track" aria-hidden="true"></span>
                {{ 'sessions.dashboard.lastMessages' | translate }}
              </label>
            </div>
          </div>

          @if (visibleRooms().length === 0) {
          <p class="sessions-empty">{{ 'sessions.dashboard.noRooms' | translate }}</p>
          } @else {
          <div class="room-grid">
            @for (room of visibleRooms(); track room.id) {
            <app-room-card
              [room]="room"
              [sessionId]="s.id"
              [now]="now()"
              [showLastMessage]="showLastMessages()"
              (pauseRoom)="roomAction('pause', $event)"
              (resumeRoom)="roomAction('resume', $event)"
              (closeRoom)="roomAction('close', $event)"
              (resetAccess)="roomAction('reset', $event)"
            />
            }
          </div>
          }
          }
        </div>
      </div>

      @if (showLinks()) {
      <app-room-links-panel [session]="s" (closed)="showLinks.set(false)" />
      }
      @if (showSettings()) {
      <app-session-settings-dialog [session]="s" (saved)="onSettingsSaved($event)" (closed)="showSettings.set(false)" />
      }
      @if (confirmEnd()) {
      <app-confirm-dialog
        [title]="'sessions.dashboard.endSession' | translate"
        [message]="'sessions.dashboard.endConfirm' | translate"
        [cancelLabel]="'sessions.create.cancel' | translate"
        [confirmLabel]="'sessions.dashboard.endConfirmYes' | translate"
        confirmClass="btn-error"
        (confirmed)="endSession()"
        (cancelled)="confirmEnd.set(false)"
      />
      }
      } @else {
      <app-session-summary [session]="s" />
      }
      } @else if (error()) {
      <p class="form-error" role="alert">{{ error() | translate }}</p>
      } @else {
      <div class="loading-container"><div class="loading-spinner"></div></div>
      }
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SessionDashboardComponent implements OnInit {
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private sessionService = inject(SessionService);

  sessionId = signal<string | null>(null);
  session = signal<SupervisedSessionDetail | null>(null);
  error = signal<string | null>(null);
  actionError = signal<string | null>(null);
  showLinks = signal(false);
  showSettings = signal(false);
  confirmEnd = signal(false);

  // The menu closes itself and puts focus back on its button, where the
  // settings dialog returns focus when it closes.
  onMoreItem(value: string): void {
    switch (value) {
      case 'pauseAll':
        this.pauseAll();
        return;
      case 'resumeAll':
        this.resumeAll();
        return;
      case 'editWelcome':
        this.showSettings.set(true);
        return;
      default:
        throw new Error(`Session dashboard menu: unknown item "${value}"`);
    }
  }

  roomQuery = signal('');
  // the overview grid is mostly there for what students write
  showLastMessages = signal(true);

  readonly now = nowSignal(CLOCK_TICK_MS);
  readonly events = connectEventSource<SessionEvent>(
    () => {
      const id = this.sessionId();
      return id ? this.sessionService.eventsUrl(id) : null;
    },
    SESSION_EVENT_NAMES,
    parseTaggedEvent,
    (event) => this.applyEvent(event),
    SSE_WATCHDOG_MS,
    SSE_RETRY_MS
  );

  private rooms = computed(() => [...(this.session()?.rooms ?? [])].sort((a, b) => a.position - b.position));
  readonly sortedRooms = this.rooms;

  // The room shown in the right pane, from ?room=; null shows the overview.
  readonly selectedRoomId = toSignal(this.route.queryParamMap.pipe(map((params) => params.get('room'))), {
    initialValue: null,
  });
  readonly selectedRoom = computed(() => {
    const id = this.selectedRoomId();
    return id ? (this.rooms().find((r) => r.id === id) ?? null) : null;
  });
  private roomChat = viewChild(RoomChatComponent);

  // The student's newest message each room had when the teacher last looked
  // at it (by sequence number). Only student lines count: an assistant reply
  // alone is not news. Rooms count as seen on first load.
  private seenStudentSeq = signal<ReadonlyMap<string, number>>(new Map());
  readonly unreadIds = computed(() => {
    const seen = this.seenStudentSeq();
    return new Set(
      this.rooms()
        .filter((r) => studentSeq(r) > (seen.get(r.id) ?? studentSeq(r)))
        .map((r) => r.id)
    );
  });
  private roomStates = computed(
    () => new Map(this.rooms().map((r) => [r.id, roomDisplayState(r, this.now(), IDLE_AFTER_MS)]))
  );

  visibleRooms = computed(() => {
    const query = this.roomQuery().trim().toLocaleLowerCase();
    return this.rooms().filter(
      (r) =>
        (r.name ?? String(r.position)).toLocaleLowerCase().includes(query)
    );
  });

  anyOpen = computed(() => (this.session()?.rooms ?? []).some((r) => r.status === 'open'));
  anyPaused = computed(() => (this.session()?.rooms ?? []).some((r) => r.status === 'paused'));
  minutesLeft = computed(() => {
    const s = this.session();
    return s ? minutesUntil(s.ends_at, this.now()) : 0;
  });
  // last minutes before the end, as on the list's live card
  endingSoon = computed(() => {
    const s = this.session();
    return !!s && new Date(s.ends_at).getTime() - this.now() <= CLOSING_SOON_MS;
  });
  progress = computed(() => {
    const s = this.session();
    return s ? elapsedFraction(s.created_at, s.ends_at, this.now()) * 100 : 0;
  });

  // The chatbot's avatar, else its persona's; a deleted chatbot gets the
  // default assistant one.
  avatarUrl(session: SupervisedSessionDetail): string {
    return session.chatbot_avatar_url ?? personaAvatarUrl(session.chatbot_persona_type ?? 'assistant');
  }

  // the browser's print dialog, where "Save as PDF" makes the export
  print(): void {
    window.print();
  }

  ngOnInit(): void {
    const id = this.route.snapshot.paramMap.get('id');
    if (!id) {
      this.error.set('sessions.errors.loadFailed');
      return;
    }
    this.sessionId.set(id);
    this.showLinks.set(this.route.snapshot.queryParamMap.get('links') === '1');
    // First paint from a plain fetch; the stream's snapshot then takes over.
    this.sessionService.get(id).subscribe({
      next: (session) => {
        this.session.set(session);
        // reached from the alerts of a sessions list card
        if (this.route.snapshot.fragment === 'watchlist') {
          const newest = newestFlagged(session.rooms);
          if (newest) this.selectRoom(newest.id);
        }
      },
      error: (err) => {
        console.error('Error loading session:', err);
        this.error.set('sessions.errors.loadFailed');
      },
    });
  }

  constructor() {
    // New rooms start as seen; the open room stays seen as messages arrive.
    effect(() => {
      const rooms = this.rooms();
      const openId = this.selectedRoom()?.id;
      untracked(() =>
        this.seenStudentSeq.update((seen) => {
          const next = new Map(seen);
          for (const r of rooms) if (!next.has(r.id) || r.id === openId) next.set(r.id, studentSeq(r));
          return next;
        })
      );
    });
  }

  selectRoom(roomId: string | null): void {
    this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { room: roomId },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }

  private applyEvent(event: SessionEvent): void {
    this.roomChat()?.applyEvent(event);
    switch (event.type) {
      case 'snapshot':
        this.session.set(event.data.session);
        break;
      case 'session':
        this.session.update((s) => (s ? { ...s, status: event.data.status, ended_at: event.data.ended_at } : s));
        break;
      case 'room':
        this.mergeRoom(event.data);
        break;
      // Message and flag events may repeat what the last snapshot already
      // holds (the server subscribes before reading it), so both only move
      // the room forward and never count twice.
      case 'message': {
        const message = event.data.message;
        this.patchRoom(event.data.room_id, (room) => ({
          ...room,
          message_count: Math.max(room.message_count, message.seq),
          last_activity_at: latestIso(room.last_activity_at, message.created_at),
          last_student_message:
            message.role === 'student' && message.seq > (room.last_student_message?.seq ?? 0)
              ? message
              : room.last_student_message,
        }));
        break;
      }
      case 'flag': {
        const flag = event.data.flag;
        this.patchRoom(event.data.room_id, (room) => {
          if (room.latest_flag && Date.parse(flag.created_at) <= Date.parse(room.latest_flag.created_at)) return room;
          return {
            ...room,
            flag_count: room.flag_count + 1,
            latest_flag: flag,
            max_flag_severity:
              room.max_flag_severity && SEVERITY_RANK[room.max_flag_severity] >= SEVERITY_RANK[flag.severity]
                ? room.max_flag_severity
                : flag.severity,
          };
        });
        break;
      }
    }
  }

  mergeRoom(room: RoomOut): void {
    this.session.update((s) =>
      s ? { ...s, rooms: s.rooms.map((r) => (r.id === room.id ? room : r)) } : s
    );
  }

  private patchRoom(roomId: string, patch: (room: RoomOut) => RoomOut): void {
    this.session.update((s) =>
      s ? { ...s, rooms: s.rooms.map((r) => (r.id === roomId ? patch(r) : r)) } : s
    );
  }

  roomAction(action: 'pause' | 'resume' | 'close' | 'reset', roomId: string): void {
    const id = this.sessionId();
    if (!id) return;
    this.actionError.set(null);
    const call = {
      pause: () => this.sessionService.pauseRoom(id, roomId),
      resume: () => this.sessionService.resumeRoom(id, roomId),
      close: () => this.sessionService.closeRoom(id, roomId),
      reset: () => this.sessionService.resetRoomAccess(id, roomId),
    }[action];
    call().subscribe({
      next: (room) => this.mergeRoom(room),
      error: (err) => {
        console.error(`Room action ${action} failed:`, err);
        this.actionError.set('sessions.errors.actionFailed');
      },
    });
  }

  onSettingsSaved(session: SupervisedSessionDetail): void {
    this.session.set(session);
    this.showSettings.set(false);
  }

  pauseAll(): void {
    this.sessionCall(this.sessionService.pauseAll.bind(this.sessionService));
  }

  resumeAll(): void {
    this.sessionCall(this.sessionService.resumeAll.bind(this.sessionService));
  }

  endSession(): void {
    this.confirmEnd.set(false);
    this.sessionCall(this.sessionService.end.bind(this.sessionService));
  }

  private sessionCall(
    call: (id: string) => ReturnType<SessionService['end']>
  ): void {
    const id = this.sessionId();
    if (!id) return;
    this.actionError.set(null);
    call(id).subscribe({
      next: (session) => this.session.set(session),
      error: (err) => {
        console.error('Session action failed:', err);
        this.actionError.set('sessions.errors.actionFailed');
      },
    });
  }
}
