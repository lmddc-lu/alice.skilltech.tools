import { ChangeDetectionStrategy, Component, ElementRef, Injector, afterNextRender, computed, inject, input, model, output } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { RoomOut } from '../../../../interfaces/session-i';
import { IDLE_AFTER_MS } from '../sessions.constants';
import { RoomDisplayState, roomDisplayState, secondsSince, shortDuration } from '../session-format';

type RailGroupId = 'alerts' | 'followUp' | 'active' | 'closed';

interface RailItem {
  room: RoomOut;
  state: RoomDisplayState;
  // since the last activity, else since joining
  elapsed: { key: string; count: number } | null;
}

// Which group a room falls in: flags first, then rooms that need a nudge
// (idle, not joined, paused), then the ones going well, then closed ones.
function groupOf(room: RoomOut, state: RoomDisplayState): RailGroupId {
  if (room.flag_count > 0 && state !== 'closed') return 'alerts';
  if (state === 'closed') return 'closed';
  if (state === 'active') return 'active';
  return 'followUp';
}

const GROUP_ORDER: RailGroupId[] = ['alerts', 'followUp', 'active', 'closed'];

const flagTime = (room: RoomOut) => (room.latest_flag ? Date.parse(room.latest_flag.created_at) : 0);

// Keys typed in these are text, not rail navigation.
function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return !!el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName));
}

// Left column of the live session dashboard: a search, the overview entry,
// then every room grouped by what it needs from the teacher.
@Component({
  selector: 'app-room-rail',
  imports: [TranslatePipe],
  host: {
    class: 'room-rail',
    '(document:keydown)': 'onKeydown($event)',
  },
  template: `
    <div class="room-rail-search">
      <img src="/icons/search.svg" alt="" width="15" height="15" aria-hidden="true" />
      <input
        type="search"
        [placeholder]="'sessions.rail.search' | translate"
        [attr.aria-label]="'sessions.rail.search' | translate"
        [value]="query()"
        (input)="query.set($any($event.target).value)"
      />
    </div>

    <nav [attr.aria-label]="'sessions.rail.label' | translate">
      <button
        type="button"
        class="room-rail-item room-rail-overview"
        [class.is-selected]="selectedId() === null"
        [attr.aria-current]="selectedId() === null ? 'true' : null"
        (click)="selected.emit(null)"
      >
        <span class="room-rail-overview-icon" aria-hidden="true"></span>
        <span class="room-rail-name">{{ 'sessions.rail.overview' | translate }}</span>
        <span class="room-rail-count">{{ rooms().length }}</span>
      </button>

      @for (group of groups(); track group.id) {
      <!-- one block per group: its title, then its rooms on their own line -->
      <section class="room-rail-block" [attr.aria-labelledby]="'room-rail-' + group.id">
      <h4 class="room-rail-group" [id]="'room-rail-' + group.id" [attr.data-group]="group.id">
        {{ 'sessions.rail.' + group.id | translate }}
        <span class="room-rail-group-count">{{ group.items.length }}</span>
      </h4>
      <div class="room-rail-items">
      @for (item of group.items; track item.room.id) {
      @let name = item.room.name || ('sessions.room.unnamed' | translate : { n: item.room.position });
      <button
        type="button"
        class="room-rail-item"
        [class.is-unread]="unreadIds().has(item.room.id)"
        [class.is-selected]="selectedId() === item.room.id"
        [attr.aria-current]="selectedId() === item.room.id ? 'true' : null"
        (click)="selected.emit(item.room.id)"
      >
        <span class="room-rail-text">
          <span class="room-rail-name">
            {{ name }}
            @if (unreadIds().has(item.room.id)) {
            <span class="room-rail-unread" role="img" [attr.aria-label]="'sessions.rail.unread' | translate"></span>
            }
          </span>
          @if (group.id === 'alerts' && item.elapsed; as time) {
          <span class="room-rail-sub">
            {{ 'sessions.dashboard.ago' | translate : { time: (time.key | translate : { count: time.count }) } }}
          </span>
          }
        </span>

        @switch (group.id) {
        @case ('alerts') {
        <span class="warning-mask-icon room-rail-flag" role="img" [attr.aria-label]="'sessions.room.flagged' | translate"></span>
        }
        @case ('active') {
        <span class="room-rail-dot is-active" role="img" [attr.aria-label]="'sessions.room.state.active' | translate"></span>
        }
        @case ('closed') {
        <span class="room-rail-status">{{ 'sessions.rail.closedLabel' | translate }}</span>
        }
        @default {
        <span class="room-rail-status" [attr.data-state]="item.state">
          <span class="room-rail-status-icon" aria-hidden="true"></span>
          <!-- written out on hover only; screen readers always get it -->
          <span class="room-rail-status-label">
            @if (item.state === 'idle' && item.elapsed; as time) {
            {{ 'sessions.rail.idleFor' | translate : { time: (time.key | translate : { count: time.count }) } }}
            } @else if (item.state === 'waiting') {
            {{ 'sessions.rail.notJoined' | translate }}
            } @else {
            {{ 'sessions.rail.paused' | translate }}
            }
          </span>
        </span>
        }
        }
      </button>
      }
      </div>
      </section>
      }

      @if (query().trim() && groups().length === 0) {
      <p class="room-rail-empty">{{ 'sessions.dashboard.noRooms' | translate }}</p>
      }
    </nav>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RoomRailComponent {
  rooms = input.required<RoomOut[]>();
  now = input.required<number>();
  selectedId = input<string | null>(null);
  // rooms with messages the teacher has not seen yet
  unreadIds = input<ReadonlySet<string>>(new Set());
  query = model('');

  // a room id, or null for the overview
  selected = output<string | null>();

  groups = computed(() => {
    const query = this.query().trim().toLocaleLowerCase();
    const now = this.now();
    const byGroup = new Map<RailGroupId, RailItem[]>();
    for (const room of this.rooms()) {
      if (query && !(room.name ?? String(room.position)).toLocaleLowerCase().includes(query)) continue;
      const state = roomDisplayState(room, now, IDLE_AFTER_MS);
      const since = secondsSince(room.last_activity_at ?? room.bound_at, now);
      const item: RailItem = { room, state, elapsed: since === null ? null : shortDuration(since) };
      const id = groupOf(room, state);
      byGroup.set(id, [...(byGroup.get(id) ?? []), item]);
    }
    // the newest alert first: it is the one asking for a reaction
    byGroup.get('alerts')?.sort((a, b) => flagTime(b.room) - flagTime(a.room));
    return GROUP_ORDER.filter((id) => byGroup.has(id)).map((id) => ({ id, items: byGroup.get(id)! }));
  });

  // Overview first, then the rooms in the order shown.
  private order = computed<(string | null)[]>(() => [
    null,
    ...this.groups().flatMap((g) => g.items.map((i) => i.room.id)),
  ]);

  private host = inject(ElementRef<HTMLElement>);
  private injector = inject(Injector);

  // Up / down move through the rail, Escape goes back to the overview;
  // not while typing or while a dialog or menu is open.
  onKeydown(event: KeyboardEvent): void {
    if (event.altKey || event.ctrlKey || event.metaKey || isTyping(event.target)) return;
    // an open dialog or menu has its own keys (Escape closes it); a closed
    // Angular Aria menu stays in the page with data-visible="false"
    if (document.querySelector('[aria-modal="true"], [role="menu"]:not([data-visible="false"])')) return;
    const order = this.order();
    const current = order.indexOf(this.selectedId());
    let next: string | null | undefined;
    if (event.key === 'ArrowDown') next = order[Math.min(current + 1, order.length - 1)];
    else if (event.key === 'ArrowUp') next = order[Math.max(current - 1, 0)];
    else if (event.key === 'Escape' && this.selectedId() !== null) next = null;
    else return;
    event.preventDefault();
    if (next === this.selectedId()) return;
    this.selected.emit(next ?? null);
    afterNextRender(
      () => this.host.nativeElement.querySelector('.room-rail-item.is-selected')?.scrollIntoView({ block: 'nearest' }),
      { injector: this.injector }
    );
  }
}
