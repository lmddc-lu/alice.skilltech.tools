import { ChangeDetectionStrategy, Component, ElementRef, computed, inject, input, signal } from '@angular/core';
import { PluralKeyPipe } from '../../../../core/plural-key.pipe';
import { TranslatePipe } from '@ngx-translate/core';
import { RoomSummary, SupervisedSessionDetail } from '../../../../interfaces/session-i';

interface SummaryColumn {
  titleKey: string;
  points: string[];
}

interface SummaryView {
  columns: SummaryColumn[];
  flagged: string[];
  // first point of difficulty, shown under a closed room's name
  preview: string;
}

// The pipeline returns the summary as five lists of plain-text points in the
// session language. Flagged content becomes the alert banner, the others the
// columns, titled in the interface language.
export function summaryView(summary: RoomSummary): SummaryView {
  return {
    columns: [
      { titleKey: 'sessions.summary.sections.questions', points: summary.questions },
      { titleKey: 'sessions.summary.sections.topics', points: summary.topics },
      { titleKey: 'sessions.summary.sections.difficulties', points: summary.difficulties },
      { titleKey: 'sessions.summary.sections.followUp', points: summary.follow_up },
    ],
    flagged: summary.flagged.map(dropFlagCount),
    preview: summary.difficulties[0] ?? '',
  };
}

// The banner title already gives the count, so a leading "1 message flagged
// for ..." in a point is cut down to what follows "for" (fr/en/de/lb).
function dropFlagCount(point: string): string {
  return point.replace(
    /^\s*\d+\s+.*?\b(?:pour|for|wegen|fir)\s+(\S)/i,
    (_m, first: string) => first.toUpperCase()
  );
}

// The record of an ended session: what is kept once transcripts are gone.
@Component({
  selector: 'app-session-summary',
  imports: [TranslatePipe, PluralKeyPipe],
  template: `
    <div class="session-summary">
      @let active = activeRooms();
      @if (active.length) {
      <div class="session-summary-toolbar">
        <h3 class="session-summary-heading">
          {{ 'sessions.summary.participants' | translate }} · <strong>{{ active.length }} / {{ session().rooms.length }}</strong>
        </h3>
        @if (active.length > 1) {
        @let expanded = allOpen();
        <button type="button" class="session-summary-toggle" (click)="toggleAll()" [attr.aria-expanded]="expanded">
          {{ (expanded ? 'sessions.summary.collapseAll' : 'sessions.summary.expandAll') | translate }}
          <img [src]="expanded ? '/icons/chevron-up.svg' : '/icons/chevron-down.svg'" alt="" width="16" height="16" aria-hidden="true" />
        </button>
        }
      </div>
      }
      @if (active.length) {
      <div class="room-summary-group">
        @for (room of active; track room.id) {
        <details class="room-summary" [open]="openIds().has(room.id)" (toggle)="onToggle(room.id, $event)">
          <summary>
            <span class="room-summary-heading">
              <span class="room-summary-title">{{ room.name || ('sessions.room.unnamed' | translate : { n: room.position }) }}</span>
              @if (summaryViews().get(room.id); as parts) {
              @if (parts.preview) {
              <span class="room-summary-preview">
                <span class="room-summary-preview-icon" aria-hidden="true"></span>
                <span class="room-summary-preview-text">{{ parts.preview }}</span>
              </span>
              } @else {
              <span class="room-summary-preview is-clear">
                <span class="room-summary-preview-icon" aria-hidden="true"></span>
                <span class="room-summary-preview-text">{{ 'sessions.summary.noDifficulty' | translate }}</span>
              </span>
              }
              }
            </span>
            <span class="room-summary-meta">
              {{ 'sessions.room.messages' | pluralKey : room.message_count | translate : { count: room.message_count } }}
              @if (room.flag_count > 0) {
              ·
              <span class="room-summary-alerts">
                <span class="warning-mask-icon" aria-hidden="true"></span>
                {{ 'sessions.card.alerts' | pluralKey : room.flag_count | translate : { count: room.flag_count } }}
              </span>
              }
            </span>
            <span class="room-summary-chevron" aria-hidden="true"></span>
          </summary>
          <div class="room-summary-body">
            @switch (room.summary_status) { @case ('done') {
            @if (summaryViews().get(room.id); as view) {
            <div class="room-summary-columns">
              @for (col of view.columns; track col.titleKey) {
              <section class="room-summary-column">
                <h4>{{ col.titleKey | translate }}</h4>
                @if (col.points.length) {
                <ul>
                  @for (point of col.points; track $index) {
                  <li>{{ point }}</li>
                  }
                </ul>
                } @else {
                <p class="room-summary-column-empty">{{ 'sessions.summary.nothingNoted' | translate }}</p>
                }
              </section>
              }
            </div>
            @if (room.flag_count > 0) {
            <div class="room-summary-flag" role="note">
              <span class="room-summary-flag-icon" aria-hidden="true">
                <span class="warning-mask-icon"></span>
              </span>
              <div class="room-summary-flag-text">
                <p class="room-summary-flag-title">
                  {{ 'sessions.summary.flaggedMessages' | pluralKey : room.flag_count | translate : { count: room.flag_count } }}
                </p>
                <ul>
                  @for (point of view.flagged; track $index) {
                  <li>{{ point }}</li>
                  }
                </ul>
              </div>
            </div>
            }
            } @else {
            <p class="room-summary-empty">{{ 'sessions.summary.noConversation' | translate }}</p>
            }
            } @case ('failed') {
            <p class="room-summary-empty">{{ 'sessions.summary.failed' | translate }}</p>
            } @case ('pending') {
            <p class="room-summary-empty">{{ 'sessions.summary.generating' | translate }}</p>
            } @default {
            <p class="room-summary-empty">{{ 'sessions.summary.roomOpen' | translate }}</p>
            } }
          </div>
        </details>
        }
      </div>
      }

      @let inactive = inactiveRooms();
      @if (inactive.length) {
      <section class="room-summary-inactive">
        <div class="room-summary-inactive-head">
          <h3>
            <span class="room-summary-inactive-icon" aria-hidden="true"></span>
            {{ 'sessions.summary.inactive' | translate }} · {{ inactive.length }}
          </h3>
          <span class="room-summary-inactive-hint">{{ 'sessions.summary.noMessage' | translate }}</span>
        </div>
        <ul>
          @for (room of inactive; track room.id) {
          <li>
            {{ room.name || ('sessions.room.unnamed' | translate : { n: room.position }) }}
            @if (!room.bound) {
            <span class="room-summary-never">· {{ 'sessions.summary.neverJoined' | translate }}</span>
            }
          </li>
          }
        </ul>
      </section>
      }

      <div class="session-summary-notice" role="note">
        <img src="/icons/lock.svg" alt="" width="16" height="16" aria-hidden="true" />
        <span>{{ 'sessions.summary.storageNotice' | translate }} {{ 'sessions.summary.aiGenerated' | translate }}</span>
      </div>
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    '(window:beforeprint)': 'expandForPrint()',
    '(window:afterprint)': 'restoreAfterPrint()',
  },
})
export class SessionSummaryComponent {
  session = input.required<SupervisedSessionDetail>();

  // Rooms with at least one message get a summary; the others are only listed.
  // Rooms with alerts come first, then the session's own order.
  readonly activeRooms = computed(() =>
    this.session()
      .rooms.filter((r) => r.message_count > 0)
      .sort((a, b) => b.flag_count - a.flag_count || a.position - b.position)
  );
  readonly inactiveRooms = computed(() => this.session().rooms.filter((r) => r.message_count === 0));

  // Rooms the teacher opened; all start closed.
  readonly openIds = signal<ReadonlySet<string>>(new Set());
  readonly allOpen = computed(() => {
    const open = this.openIds();
    return this.activeRooms().every((r) => open.has(r.id));
  });

  onToggle(roomId: string, event: Event): void {
    const isOpen = (event.target as HTMLDetailsElement).open;
    if (isOpen === this.openIds().has(roomId)) return;
    this.openIds.update((ids) => {
      const next = new Set(ids);
      if (isOpen) next.add(roomId);
      else next.delete(roomId);
      return next;
    });
  }

  toggleAll(): void {
    this.openIds.set(this.allOpen() ? new Set() : new Set(this.activeRooms().map((r) => r.id)));
  }

  // Each stored summary as columns, banner points and preview, keyed by room id.
  readonly summaryViews = computed(() => {
    const views = new Map<string, SummaryView>();
    for (const room of this.session().rooms) {
      if (room.summary) views.set(room.id, summaryView(room.summary));
    }
    return views;
  });

  private host = inject(ElementRef<HTMLElement>);
  private closedBeforePrint: HTMLDetailsElement[] = [];

  // Only the first room starts open; the PDF needs every summary.
  expandForPrint(): void {
    this.closedBeforePrint = Array.from(
      this.host.nativeElement.querySelectorAll('details.room-summary:not([open])')
    );
    this.closedBeforePrint.forEach((d) => (d.open = true));
  }

  restoreAfterPrint(): void {
    this.closedBeforePrint.forEach((d) => (d.open = false));
    this.closedBeforePrint = [];
  }
}
