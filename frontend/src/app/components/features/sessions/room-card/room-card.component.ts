import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';
import { Menu, MenuContent, MenuItem, MenuTrigger } from '@angular/aria/menu';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { RoomOut } from '../../../../interfaces/session-i';
import { IDLE_AFTER_MS } from '../sessions.constants';
import { roomDisplayState, secondsSince, shortDuration } from '../session-format';

// One room on the live dashboard, as a compact tile: the whole tile opens the
// room, the status line says what is happening ("Active · 22 s", "En attente
// · CODE"). A flagged room is never colour alone: the tile also carries a
// warning icon with a written label. Pause, device reset and close sit in a
// menu shown on hover or focus; closing (terminal) asks first.
@Component({
  selector: 'app-room-card',
  imports: [TranslatePipe, RouterLink, Menu, MenuContent, MenuItem, MenuTrigger],
  template: `
    <article
      class="room-card"
      [class]="'state-' + state()"
      [class.flagged]="room().flag_count > 0"
    >
      <a class="room-card-link" [routerLink]="['/sessions', sessionId()]" [queryParams]="{ room: room().id }">
        <span class="room-card-head">
          <span class="room-card-title">{{ room().name || ('sessions.room.unnamed' | translate : { n: room().position }) }}</span>
          @if (room().flag_count > 0) {
          <span
            class="warning-mask-icon room-card-flag"
            role="img"
            [attr.aria-label]="'sessions.room.flagged' | translate"
            [title]="'sessions.room.flagged' | translate"
          ></span>
          }
        </span>
        <span class="room-state" [attr.data-state]="state()">
          <span class="room-state-dot" aria-hidden="true"></span>
          {{ 'sessions.room.state.' + state() | translate }}
          @if ((state() === 'active' || state() === 'idle') && elapsed(); as time) {
          · {{ time.key | translate : { count: time.count } }}
          } @else if (state() === 'waiting' && room().access_code) {
          · <code>{{ room().access_code }}</code>
          }
        </span>
        @if (showLastMessage() && room().last_student_message; as message) {
        <span class="room-card-preview">{{ message.content }}</span>
        }
        @if (room().summary_status === 'pending') {
        <span class="room-card-note">{{ 'sessions.summary.generating' | translate }}</span>
        } @else if (room().summary_status === 'failed') {
        <span class="room-card-note">{{ 'sessions.summary.failed' | translate }}</span>
        }
      </a>

      @if (room().status !== 'closed') {
      <div class="room-card-menu">
        <button
          class="btn btn-ghost btn-sm room-card-menu-trigger"
          type="button"
          ngMenuTrigger
          [menu]="menu"
          [attr.aria-label]="'sessions.room.moreActions' | translate"
          [title]="'sessions.room.moreActions' | translate"
        >
          <span aria-hidden="true">⋯</span>
        </button>
        <div class="room-card-menu-list" ngMenu #menu="ngMenu" (itemSelected)="onMenuItem($event)">
          <ng-template ngMenuContent>
            @if (room().status === 'open') {
            <div ngMenuItem value="pause">{{ 'sessions.room.pause' | translate }}</div>
            } @else if (room().status === 'paused') {
            <div ngMenuItem value="resume">{{ 'sessions.room.resume' | translate }}</div>
            }
            @if (room().bound) {
            <div ngMenuItem value="reset" [title]="'sessions.room.resetDeviceHint' | translate">
              {{ 'sessions.room.resetDevice' | translate }}
            </div>
            }
            <div ngMenuItem value="close" class="danger">{{ 'sessions.room.close' | translate }}</div>
          </ng-template>
        </div>
      </div>
      }

      @if (confirmClose()) {
      <div class="room-card-confirm" role="alertdialog">
        <span>{{ 'sessions.room.closeConfirm' | translate }}</span>
        <div class="room-card-confirm-actions">
          <button class="btn btn-error btn-sm" type="button" (click)="confirmCloseRoom()">{{ 'sessions.room.closeConfirmYes' | translate }}</button>
          <button class="btn btn-ghost btn-sm" type="button" (click)="confirmClose.set(false)">{{ 'sessions.create.cancel' | translate }}</button>
        </div>
      </div>
      }
    </article>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RoomCardComponent {
  room = input.required<RoomOut>();
  sessionId = input.required<string>();
  now = input.required<number>();
  // "Derniers messages": show the student's newest message on the tile
  showLastMessage = input.required<boolean>();

  pauseRoom = output<string>();
  resumeRoom = output<string>();
  closeRoom = output<string>();
  resetAccess = output<string>();

  confirmClose = signal(false);

  state = computed(() => roomDisplayState(this.room(), this.now(), IDLE_AFTER_MS));
  // Time since the last message, or since joining when nobody wrote yet.
  elapsed = computed(() => {
    const seconds = secondsSince(this.room().last_activity_at ?? this.room().bound_at, this.now());
    return seconds === null ? null : shortDuration(seconds);
  });

  // The menu closes itself and puts focus back on its button.
  onMenuItem(value: string): void {
    const roomId = this.room().id;
    switch (value) {
      case 'pause':
        this.pauseRoom.emit(roomId);
        return;
      case 'resume':
        this.resumeRoom.emit(roomId);
        return;
      case 'reset':
        this.resetAccess.emit(roomId);
        return;
      case 'close':
        this.confirmClose.set(true);
        return;
      default:
        throw new Error(`Room card menu: unknown item "${value}"`);
    }
  }

  confirmCloseRoom(): void {
    this.confirmClose.set(false);
    this.closeRoom.emit(this.room().id);
  }
}
