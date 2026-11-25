import {
  ChangeDetectionStrategy,
  Component,
  computed,
  input,
  output,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { QRCodeComponent } from 'angularx-qrcode';
import { RoomOut, SupervisedSessionDetail } from '../../../../interfaces/session-i';
import { entryUrl } from '../session-format';
import { ModalDialogDirective } from '../../../../core/modal-dialog.directive';

// Copies through a hidden selection, for when the clipboard API is missing.
function copyWithSelection(value: string): boolean {
  const area = document.createElement('textarea');
  area.value = value;
  area.setAttribute('readonly', '');
  area.style.position = 'fixed';
  area.style.opacity = '0';
  document.body.appendChild(area);
  area.select();
  const ok = document.execCommand('copy');
  area.remove();
  return ok;
}

// What the big screen shows: one group's code, or every code at once.
type Stage = { kind: 'room'; room: RoomOut } | { kind: 'all' };

// What students need to enter: the one join link, and the session code (open
// sessions) or each group's code (named sessions), each with a QR code that
// opens the join page with the code filled in. Groups still waiting for a
// device come first. A full-screen stage shows one code, or all of them, large
// enough to project in class. The QR component is used directly (not the
// chatbot QR modal, whose download picks the first canvas on the page and
// would break with many).
@Component({
  selector: 'app-room-links-panel',
  imports: [TranslatePipe, RouterLink, QRCodeComponent, ModalDialogDirective],
  template: `
    @let s = session();
    <dialog appModalDialog class="modal-container room-links-modal" aria-labelledby="room-links-title" (dismissed)="closed.emit()">
      <div class="modal-header">
        <h2 id="room-links-title">{{ 'sessions.links.title' | translate }}</h2>
        <button type="button" class="close-button" [attr.aria-label]="'sessions.links.close' | translate" (click)="closed.emit()">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" /></svg>
        </button>
      </div>
      <div class="modal-content">
        <p class="room-links-intro" id="room-links-intro">{{ 'sessions.links.intro' | translate }}</p>
        <div class="room-links-url">
          <input type="text" readonly [value]="s.join_url" aria-labelledby="room-links-intro" (focus)="$any($event.target).select()" />
          <button type="button" class="btn btn-ghost btn-sm room-links-copy" [class.is-copied]="copied() === s.join_url" (click)="copy(s.join_url)">
            <span aria-live="polite">{{ (copied() === s.join_url ? 'sessions.links.copied' : 'sessions.links.copy') | translate }}</span>
            <img [src]="copied() === s.join_url ? '/icons/check.svg' : '/icons/copy.svg'" alt="" width="14" height="14" aria-hidden="true" />
          </button>
        </div>

        @if (s.access_code; as code) {
        <div class="room-links-session">
          <p class="room-links-session-code">
            {{ 'sessions.links.sessionCode' | translate }}
            <button type="button" class="room-links-code" [class.is-copied]="copied() === code" [attr.aria-label]="'sessions.links.copyCode' | translate : { code }" (click)="copy(code)">
              {{ code }}
              <img [src]="copied() === code ? '/icons/check.svg' : '/icons/copy.svg'" alt="" width="13" height="13" aria-hidden="true" />
            </button>
            <span class="room-links-copied" aria-live="polite">{{ copied() === code ? ('sessions.links.copied' | translate) : '' }}</span>
          </p>
          <p class="form-hint">{{ 'sessions.links.openHint' | translate }}</p>
          <qrcode [qrdata]="entryUrl(s.join_url, code)" [width]="160" [errorCorrectionLevel]="'M'"></qrcode>
        </div>
        } @else {
        <table class="room-links-table">
          <thead>
            <tr>
              <th scope="col">{{ 'sessions.links.room' | translate }}</th>
              <th scope="col">{{ 'sessions.links.code' | translate }}</th>
              <th scope="col">{{ 'sessions.links.status' | translate }}</th>
              <th scope="col"><span class="sr-only">{{ 'sessions.links.qr' | translate }}</span></th>
            </tr>
          </thead>
          <tbody>
            @for (room of rooms(); track room.id) {
            @let name = room.name || ('sessions.room.unnamed' | translate : { n: room.position });
            <tr [class.is-joined]="room.bound">
              <td class="room-links-name">{{ name }}</td>
              @if (room.access_code; as code) {
              <td>
                <button type="button" class="room-links-code" [class.is-copied]="copied() === code" [attr.aria-label]="'sessions.links.copyCode' | translate : { code }" (click)="copy(code)">
                  {{ code }}
                  <img [src]="copied() === code ? '/icons/check.svg' : '/icons/copy.svg'" alt="" width="13" height="13" aria-hidden="true" />
                </button>
                <span class="room-links-copied" aria-live="polite">{{ copied() === code ? ('sessions.links.copied' | translate) : '' }}</span>
              </td>
              <td>
                <span class="room-links-status" [attr.data-state]="room.bound ? 'joined' : 'waiting'">
                  {{ (room.bound ? 'sessions.links.joined' : 'sessions.links.waiting') | translate }}
                </span>
              </td>
              <td class="room-links-qr-cell">
                <button type="button" class="room-links-qr" [attr.aria-label]="'sessions.links.enlarge' | translate : { name }" (click)="openStage({ kind: 'room', room })">
                  <qrcode [qrdata]="entryUrl(s.join_url, code)" [width]="80" [margin]="0" [errorCorrectionLevel]="'M'"></qrcode>
                </button>
              </td>
              } @else {
              <td colspan="3"></td>
              }
            </tr>
            }
          </tbody>
        </table>
        }
      </div>
      <div class="modal-footer">
        <button type="button" class="btn btn-secondary" (click)="openStage({ kind: 'all' })">
          {{ 'sessions.links.project' | translate }}
          <img src="/icons/maximize.svg" alt="" width="15" height="15" aria-hidden="true" />
        </button>
        <a class="btn btn-primary" [routerLink]="['/sessions', s.id, 'print']">
          {{ 'sessions.links.print' | translate }}
          <img src="/icons/printer.svg" alt="" width="15" height="15" aria-hidden="true" />
        </a>
      </div>
    </dialog>

    @if (stage(); as st) {
    <!-- full screen, to project in class; a second modal above the panel -->
    <dialog appModalDialog class="room-links-stage" [attr.aria-label]="'sessions.links.project' | translate" (dismissed)="closeStage()">
      <button type="button" class="close-button room-links-stage-close" [attr.aria-label]="'sessions.links.closeStage' | translate" (click)="closeStage()">
        <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" /></svg>
      </button>
      <p class="room-links-stage-url">{{ s.join_url }}</p>

      @if (st.kind === 'room') {
      @let code = st.room.access_code ?? '';
      <div class="room-links-stage-single">
        <qrcode [qrdata]="entryUrl(s.join_url, code)" [width]="320" [margin]="0" [errorCorrectionLevel]="'M'"></qrcode>
        <p class="room-links-stage-name">{{ st.room.name || ('sessions.room.unnamed' | translate : { n: st.room.position }) }}</p>
        <p class="room-links-stage-code">{{ code }}</p>
      </div>
      } @else if (s.access_code; as code) {
      <div class="room-links-stage-single">
        <qrcode [qrdata]="entryUrl(s.join_url, code)" [width]="320" [margin]="0" [errorCorrectionLevel]="'M'"></qrcode>
        <p class="room-links-stage-code">{{ code }}</p>
      </div>
      } @else {
      <ul class="room-links-stage-grid">
        @for (room of rooms(); track room.id) {
        <li [class.is-joined]="room.bound">
          <span class="room-links-stage-name">{{ room.name || ('sessions.room.unnamed' | translate : { n: room.position }) }}</span>
          <span class="room-links-stage-code">{{ room.access_code }}</span>
        </li>
        }
      </ul>
      }
    </dialog>
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RoomLinksPanelComponent {
  session = input.required<SupervisedSessionDetail>();
  closed = output<void>();

  // the value copied last (the link or a code), to say "Copied" next to it
  copied = signal<string | null>(null);
  stage = signal<Stage | null>(null);
  entryUrl = entryUrl;

  // groups still waiting for a device first: those are the ones to help
  rooms = computed(() =>
    [...this.session().rooms].sort((a, b) => Number(a.bound) - Number(b.bound) || a.position - b.position)
  );

  private copiedTimer: ReturnType<typeof setTimeout> | undefined;

  // The stage opens as its own modal above the panel, so Escape closes the
  // big screen first, then the panel. Its close button is its first control
  // and takes focus when it opens.
  openStage(stage: Stage): void {
    this.stage.set(stage);
  }

  closeStage(): void {
    this.stage.set(null);
  }

  async copy(value: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      // no clipboard API (insecure origin, denied permission): old way
      if (!copyWithSelection(value)) {
        console.error('Failed to copy:', value);
        return;
      }
    }
    this.copied.set(value);
    clearTimeout(this.copiedTimer);
    this.copiedTimer = setTimeout(() => this.copied.set(null), 2000);
  }
}
