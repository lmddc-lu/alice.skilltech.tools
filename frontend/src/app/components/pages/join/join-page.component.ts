import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  OnInit,
  afterRenderEffect,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { brandingColorStyle } from '../../../core/branding-colors';
import { LocalizedDatePipe } from '../../../core/localized-date.pipe';
import { injectInterfaceLanguage } from '../../../core/interface-language';
import { RoomService } from '../../../services/sessions/room.service';
import { RoomEntryInfo } from '../../../interfaces/session-i';
import { isRateLimited, roomAccessErrorCode } from '../../features/sessions/session-format';

// Router state the room page passes when the teacher detached this device.
export interface JoinPageState {
  // translation key of the reason the student was sent here, shown on the card
  errorKey: string;
}

// code: the student types the code from the teacher. checking: the code is
// being looked up. gate: the code is valid; the student confirms, with a
// nickname in open sessions, and enters.
type JoinPhase = 'code' | 'checking' | 'gate';

// The one join page of every supervised session. A code leads to a room
// (named sessions) or to a session that hands out a free room (open
// sessions); entering sets the room cookie and moves on to the room page.
// /join/:code is the QR target and skips typing.
@Component({
  selector: 'app-join-page',
  imports: [FormsModule, TranslatePipe, LocalizedDatePipe],
  template: `
    <div class="chat-page room-page" [style]="brandingStyle()">
      <div class="access-dialog-container">
        @if (phase() === 'gate' && entry(); as entry) {
        <form class="access-dialog room-gate" (ngSubmit)="enter()">
          <p class="room-gate-kicker">{{ entry.chatbot_name }}</p>
          <h2 class="dialog-title">
            {{ entry.room_name || ('room.gate.title' | translate) }}
          </h2>
          <p class="dialog-description">
            {{ entry.session_title }} ·
            {{ 'room.gate.endsAt' | translate : { time: (entry.ends_at | localizedDate : 'shortTime') } }}
          </p>

          @if (error()) {
          <div class="password-error" role="alert">
            <span class="password-error-icon" aria-hidden="true"></span>
            <span>{{ error() | translate }}</span>
          </div>
          }

          @if (entry.requires_pseudonym) {
          <div class="form-group">
            <label class="form-label required" for="room-pseudonym">
              {{ 'room.gate.pseudonymLabel' | translate }}
            </label>
            <input
              id="room-pseudonym"
              name="pseudonym"
              class="form-input"
              type="text"
              maxlength="40"
              autocomplete="off"
              enterkeyhint="go"
              [(ngModel)]="pseudonym"
              [placeholder]="'room.gate.pseudonymPlaceholder' | translate"
              [disabled]="entering()"
            />
          </div>
          }

          <div class="room-notice" role="note">
            <span class="room-notice-icon">
              <img src="/icons/eye.svg" alt="" width="18" height="18" />
            </span>
            <div>
              <h3>{{ 'room.gate.transparencyTitle' | translate }}</h3>
              <p>{{ 'room.gate.transparency' | translate }}</p>
            </div>
          </div>

          <div class="dialog-actions">
            <button type="submit" class="btn btn-primary" [disabled]="entering() || !canEnter()">
              @if (entering()) {
              <div class="loading-spinner small"></div>
              {{ 'room.gate.entering' | translate }}
              } @else {
              {{ 'room.gate.enter' | translate }}
              }
            </button>
          </div>
        </form>
        } @else {
        <form class="access-dialog room-gate" (ngSubmit)="check()">
          <h2 class="dialog-title">{{ 'room.entry.title' | translate }}</h2>
          <p class="dialog-description">{{ 'room.entry.description' | translate }}</p>

          @if (error()) {
          <div class="password-error" role="alert">
            <span class="password-error-icon" aria-hidden="true"></span>
            <span>{{ error() | translate }}</span>
          </div>
          }

          <div class="form-group">
            <label class="form-label required" for="room-code">
              {{ 'room.entry.codeLabel' | translate }}
            </label>
            <input
              #codeInput
              id="room-code"
              name="access_code"
              class="form-input room-code-input"
              type="text"
              maxlength="64"
              autocomplete="off"
              autocapitalize="characters"
              spellcheck="false"
              enterkeyhint="go"
              [(ngModel)]="accessCode"
              [placeholder]="'room.entry.codePlaceholder' | translate"
              [readonly]="phase() === 'checking'"
            />
          </div>

          <div class="dialog-actions">
            <button type="submit" class="btn btn-primary" [disabled]="phase() === 'checking' || !accessCode().trim()">
              @if (phase() === 'checking') {
              <div class="loading-spinner small"></div>
              {{ 'room.entry.checking' | translate }}
              } @else {
              {{ 'room.entry.continue' | translate }}
              }
            </button>
          </div>
        </form>
        }
      </div>
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class JoinPageComponent implements OnInit {
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private roomService = inject(RoomService);
  // picks the opening question the room starts with
  private language = injectInterfaceLanguage();
  // Read at construction, while the navigation that opened the page runs.
  private arrivalErrorKey =
    (this.router.currentNavigation()?.extras.state as JoinPageState | undefined)?.errorKey ?? null;

  phase = signal<JoinPhase>('code');
  entry = signal<RoomEntryInfo | null>(null);
  brandingStyle = computed(() =>
    brandingColorStyle(
      this.entry()?.branding?.accent_color ?? null,
      this.entry()?.branding?.header_color ?? null
    )
  );
  // translation key of the last refusal shown on the card
  error = signal<string | null>(null);
  entering = signal(false);

  accessCode = signal('');
  pseudonym = signal('');

  private codeInput = viewChild<ElementRef<HTMLInputElement>>('codeInput');

  constructor() {
    // focus the code field whenever it is shown, so the student can type
    // at once; the autofocus attribute is disallowed by the template
    // accessibility lint rules. The field is readonly, not disabled, while
    // a code is checked, so it keeps focus (and the phone keyboard stays
    // open) when the code is refused.
    afterRenderEffect(() => {
      if (this.phase() === 'code') {
        this.codeInput()?.nativeElement.focus();
      }
    });
  }

  canEnter = computed(() => {
    const entry = this.entry();
    if (!entry) return false;
    return !entry.requires_pseudonym || !!this.pseudonym().trim();
  });

  ngOnInit(): void {
    if (this.arrivalErrorKey) {
      this.error.set(this.arrivalErrorKey);
    }
    const code = this.route.snapshot.paramMap.get('code');
    if (code) {
      this.accessCode.set(code);
      this.check();
    }
  }

  // Look the code up. A browser that already holds a room for it goes
  // straight back in.
  check(): void {
    const code = this.accessCode().trim().toUpperCase();
    if (!code || this.phase() === 'checking') return;
    this.phase.set('checking');
    this.roomService.entryInfo(code).subscribe({
      next: (entry) => {
        if (entry.held_join_code) {
          this.router.navigate(['/room', entry.held_join_code], { replaceUrl: true });
          return;
        }
        this.error.set(null);
        this.entry.set(entry);
        this.phase.set('gate');
      },
      error: (err) => {
        const reason = roomAccessErrorCode(err);
        if (reason === 'room_not_found' || reason === 'session_ended') {
          this.error.set(`room.entry.errors.${reason}`);
        } else {
          console.error('Room code check failed:', { code, err });
          this.error.set(isRateLimited(err) ? 'room.entry.errors.rate_limited' : 'room.entry.errors.failed');
        }
        this.phase.set('code');
      },
    });
  }

  enter(): void {
    if (!this.canEnter() || this.entering()) return;
    const entry = this.entry()!;
    this.entering.set(true);
    this.error.set(null);
    this.roomService
      .enter({
        access_code: this.accessCode().trim().toUpperCase(),
        pseudonym: entry.requires_pseudonym ? this.pseudonym().trim() : null,
        language: this.language(),
      })
      .subscribe({
        next: (room) => {
          this.router.navigate(['/room', room.join_code], { replaceUrl: true });
        },
        error: (err) => {
          this.entering.set(false);
          if (isRateLimited(err)) {
            console.error('Room entry rate limited:', { err });
            this.error.set('room.gate.errors.rate_limited');
            return;
          }
          const reason = roomAccessErrorCode(err);
          if (reason === 'session_ended' || reason === 'room_not_found') {
            this.entry.set(null);
            this.error.set(`room.entry.errors.${reason}`);
            this.phase.set('code');
            return;
          }
          this.error.set(`room.gate.errors.${reason ?? 'failed'}`);
        },
      });
  }
}
