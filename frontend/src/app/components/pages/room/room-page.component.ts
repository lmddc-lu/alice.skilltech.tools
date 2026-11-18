import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import { ActivatedRoute, Router } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { brandingColorStyle } from '../../../core/branding-colors';
import { RoomService } from '../../../services/sessions/room.service';
import { RoomMessageOut, RoomPublicInfo } from '../../../interfaces/session-i';
import { RoomUnavailableReason, roomUnavailableReason } from '../../features/sessions/session-format';
import { JoinPageState } from '../join/join-page.component';
import { RoomChatComponent } from './room-chat.component';

// loading: checking this browser holds the room. chat: in the room.
// unavailable: the room cannot be used (unknown, ended, closed, rate limited
// or failed to load), with the reason. A browser without the room cookie is
// sent to the join page, which says why.
type RoomPhase = 'loading' | 'chat' | 'unavailable';

@Component({
  selector: 'app-room-page',
  imports: [TranslatePipe, RoomChatComponent],
  template: `
    <div class="chat-page room-page" [style]="brandingStyle()">
      @switch (phase()) { @case ('loading') {
      <div class="access-dialog-container">
        <div class="access-dialog">
          <div class="dialog-icon loading"><div class="loading-spinner"></div></div>
          <h2 class="dialog-title">{{ 'room.loading' | translate }}</h2>
        </div>
      </div>
      } @case ('unavailable') {
      <div class="access-dialog-container">
        <div class="access-dialog">
          <div class="dialog-icon error">
            <img src="/icons/icon_alert.svg" alt="" width="48" height="48" />
          </div>
          <h2 class="dialog-title">{{ 'room.unavailable.title' | translate }}</h2>
          <p class="dialog-description">
            {{ 'room.unavailable.' + (unavailableReason() ?? 'load_failed') | translate }}
          </p>
        </div>
      </div>
      } @case ('chat') {
      <app-room-chat
        [joinCode]="code()"
        [info]="info()!"
        [initialMessages]="messages()"
        (accessRevoked)="onAccessRevoked()"
      />
      } }
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RoomPageComponent implements OnInit {
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private roomService = inject(RoomService);

  code = signal('');
  phase = signal<RoomPhase>('loading');
  info = signal<RoomPublicInfo | null>(null);
  brandingStyle = computed(() =>
    brandingColorStyle(
      this.info()?.branding?.accent_color ?? null,
      this.info()?.branding?.header_color ?? null
    )
  );
  messages = signal<RoomMessageOut[]>([]);
  unavailableReason = signal<RoomUnavailableReason | null>(null);

  ngOnInit(): void {
    const code = this.route.snapshot.paramMap.get('code');
    if (!code) {
      this.unavailableReason.set('room_not_found');
      this.phase.set('unavailable');
      return;
    }
    this.code.set(code);
    this.load();
  }

  // A browser holding the room cookie goes in with its history; any other
  // browser is sent to the join page to type its code.
  private load(): void {
    const code = this.code();
    this.roomService.info(code).subscribe({
      next: (info) => {
        this.info.set(info);
        if (info.session_status === 'ended') {
          this.unavailableReason.set('session_ended');
          this.phase.set('unavailable');
          return;
        }
        if (!info.bound_here) {
          const state: JoinPageState = { errorKey: 'room.entry.errors.not_bound' };
          this.router.navigate(['/join'], { replaceUrl: true, state });
          return;
        }
        this.roomService.messages(code, 0).subscribe({
          next: (messages) => {
            this.messages.set(messages);
            this.phase.set('chat');
          },
          error: (err) => {
            console.error('Error loading room messages:', { code, err });
            this.unavailableReason.set(roomUnavailableReason(err));
            this.phase.set('unavailable');
          },
        });
      },
      error: (err) => {
        console.error('Error loading room:', { code, err });
        this.unavailableReason.set(roomUnavailableReason(err));
        this.phase.set('unavailable');
      },
    });
  }

  // The teacher detached this device: back to the join page, with an
  // explanation.
  onAccessRevoked(): void {
    const state: JoinPageState = { errorKey: 'room.gate.errors.room_access_revoked' };
    this.router.navigate(['/join'], { replaceUrl: true, state });
  }
}
