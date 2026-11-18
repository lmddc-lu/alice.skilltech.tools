import {
  ChangeDetectionStrategy,
  ChangeDetectorRef,
  Component,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import { MenuItem } from '@angular/aria/menu';
import { SessionService } from '../../../../services/sessions/session.service';
import { ChatMessage, ChatMessageRole } from '../../../../interfaces/chat-i';
import {
  RoomFlagOut,
  RoomMessageOut,
  RoomMessageRole,
  RoomOut,
  SessionEvent,
  SupervisedSessionDetail,
} from '../../../../interfaces/session-i';
import { IDLE_AFTER_MS } from '../sessions.constants';
import {
  flagReasonKey,
  mergeRoomFlags,
  mergeRoomMessages,
  roomDisplayState,
  secondsSince,
  shortDuration,
} from '../session-format';
import { ChatMessageListComponent } from '../../../shared/chat-message-list/chat-message-list.component';
import { ConversationMenuComponent } from '../../../shared/components/conversation-menu/conversation-menu.component';
import { ConfirmDialogComponent } from '../../../shared/components/confirm-dialog/confirm-dialog.component';

const ROLE_FROM_SERVER: Record<RoomMessageRole, ChatMessageRole> = {
  student: 'user',
  assistant: 'assistant',
  teacher: 'teacher',
};

function fromServer(message: RoomMessageOut): ChatMessage {
  return {
    id: message.id,
    role: ROLE_FROM_SERVER[message.role],
    content: message.content,
    timestamp: new Date(message.created_at),
  };
}

export type RoomChatAction = 'pause' | 'resume' | 'close' | 'reset';

// The live, redacted conversation of one room, in the right pane of the
// session dashboard: its undismissed flags, the messages and a composer to
// speak to the student as the teacher. The dashboard owns the event stream
// and forwards it through `applyEvent`; room actions go up as outputs.
@Component({
  selector: 'app-room-chat',
  imports: [TranslatePipe, FormsModule, ChatMessageListComponent, ConversationMenuComponent, ConfirmDialogComponent, MenuItem],
  host: { class: 'room-chat' },
  template: `
    @let r = room();
    @let label = r.name || ('sessions.room.unnamed' | translate : { n: r.position });
    <header class="room-chat-header">
      <h3>
        {{ label }}
        <span class="room-chat-meta">
          @if (r.name) {
          · {{ 'sessions.room.unnamed' | translate : { n: r.position } }}
          }
          · {{ 'sessions.room.state.' + state() | translate }}
        </span>
      </h3>
      <div class="room-chat-actions">
        @if (r.status === 'open') {
        <button class="btn btn-secondary btn-sm" type="button" (click)="action.emit('pause')">
          {{ 'sessions.room.pause' | translate }}
          <img src="/icons/pause.svg" alt="" width="14" height="14" aria-hidden="true" />
        </button>
        } @else if (r.status === 'paused') {
        <button class="btn btn-secondary btn-sm" type="button" (click)="action.emit('resume')">
          {{ 'sessions.room.resume' | translate }}
          <img src="/icons/play.svg" alt="" width="14" height="14" aria-hidden="true" />
        </button>
        }
        <app-conversation-menu
          [title]="session().title + ' - ' + label"
          [assistantLabel]="session().chatbot_name"
          [userLabel]="r.name || ('sessions.transcript.student' | translate)"
          [messages]="messages()"
          [printSource]="messagesContainer()?.nativeElement ?? null"
          [exportDisabled]="transcriptDeleted() || messages().length === 0"
          (itemSelected)="onMenuItem($event)"
        >
          <ng-template #extraItems>
            @if (r.status !== 'closed') {
            @if (r.bound) {
            <div ngMenuItem value="reset" [title]="'sessions.room.resetDeviceHint' | translate">
              {{ 'sessions.room.resetDevice' | translate }}
            </div>
            }
            <div ngMenuItem value="close" class="danger">{{ 'sessions.room.close' | translate }}</div>
            }
          </ng-template>
        </app-conversation-menu>
      </div>
    </header>

    @for (flag of activeFlags(); track flag.id) {
    <div class="room-chat-flag" role="alert">
      <span class="warning-mask-icon" aria-hidden="true"></span>
      <span class="room-chat-flag-text">
        {{ reasonKey(flag) | translate }} ·
        {{ 'sessions.dashboard.ago' | translate : { time: (ago(flag).key | translate : { count: ago(flag).count }) } }}
      </span>
      <button type="button" class="room-chat-flag-dismiss" (click)="dismissFlag(flag.id)">
        {{ 'sessions.flag.markSeen' | translate }}
      </button>
    </div>
    }

    @if (transcriptDeleted()) {
    <p class="room-summary-empty">{{ 'sessions.transcript.deleted' | translate }}</p>
    } @else {
    <div class="chat-messages room-chat-messages" #messagesContainer>
      @if (messages().length === 0) {
      <p class="room-summary-empty">{{ 'sessions.transcript.empty' | translate }}</p>
      } @else {
      <app-chat-message-list [messages]="messages()" [avatarUrl]="'/icons/avatar3.png'" [previewUrl]="previewUrlBuilder" />
      }
    </div>

    @if (r.status !== 'closed') {
    <div class="chat-input-container teacher-composer" [class.focus]="composerFocused()">
      <div class="chat-input-wrapper">
        <textarea
          #composer
          class="chat-input"
          [(ngModel)]="draft"
          (keypress)="handleKeyPress($event)"
          (focus)="composerFocused.set(true)"
          (blur)="composerFocused.set(false)"
          [placeholder]="'sessions.transcript.composerPlaceholder' | translate : { room: label }"
          rows="1"
        ></textarea>
        <button
          class="btn btn-primary btn-send"
          type="button"
          (click)="send()"
          [disabled]="!draft().trim() || sending()"
          [attr.aria-label]="'sessions.transcript.send' | translate"
          [title]="'sessions.transcript.send' | translate"
        >
          <span class="send-icon" aria-hidden="true"></span>
        </button>
      </div>
    </div>
    }
    }
    @if (error()) {
    <p class="form-error" role="alert">{{ error() | translate }}</p>
    }

    @if (confirmClose()) {
    <app-confirm-dialog
      [title]="'sessions.room.close' | translate"
      [message]="'sessions.room.closeConfirm' | translate"
      [cancelLabel]="'sessions.create.cancel' | translate"
      [confirmLabel]="'sessions.room.closeConfirmYes' | translate"
      confirmClass="btn-error"
      (confirmed)="confirmClose.set(false); action.emit('close')"
      (cancelled)="confirmClose.set(false)"
    />
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RoomChatComponent {
  private sessionService = inject(SessionService);
  private cdr = inject(ChangeDetectorRef);
  private composer = viewChild<ElementRef<HTMLTextAreaElement>>('composer');
  messagesContainer = viewChild<ElementRef<HTMLElement>>('messagesContainer');

  session = input.required<SupervisedSessionDetail>();
  room = input.required<RoomOut>();
  now = input.required<number>();

  // pause, resume, close or reset the room; the dashboard calls the API
  action = output<RoomChatAction>();
  // the room as returned after dismissing a flag
  roomUpdated = output<RoomOut>();

  // Every line here is a stored server message; they are kept with their
  // seq so a transcript fetch and stream events merge in order.
  private storedMessages = signal<RoomMessageOut[]>([]);
  messages = computed<ChatMessage[]>(() => this.storedMessages().map(fromServer));
  flags = signal<RoomFlagOut[]>([]);
  transcriptDeleted = signal(false);
  draft = signal('');
  sending = signal(false);
  composerFocused = signal(false);
  confirmClose = signal(false);
  error = signal<string | null>(null);

  private roomId = computed(() => this.room().id);

  // Room items of the conversation menu, after its export ones.
  onMenuItem(value: string): void {
    switch (value) {
      case 'reset':
        this.action.emit('reset');
        return;
      case 'close':
        this.confirmClose.set(true);
        return;
      default:
        throw new Error(`Room chat menu: unknown item "${value}"`);
    }
  }
  state = computed(() => roomDisplayState(this.room(), this.now(), IDLE_AFTER_MS));
  activeFlags = computed(() => this.flags().filter((f) => f.dismissed_at === null));

  previewUrlBuilder = (fileId: string | null): string => {
    const chatbotId = this.session().chatbot_id;
    if (!fileId || !chatbotId) return '#';
    return `/api/v2/chatbots/${chatbotId}/files/${fileId}/preview`;
  };

  constructor() {
    // A new room starts from a clean slate and loads its own conversation.
    effect(() => {
      const roomId = this.roomId();
      untracked(() => {
        this.storedMessages.set([]);
        this.flags.set([]);
        this.transcriptDeleted.set(false);
        this.draft.set('');
        this.error.set(null);
        this.loadTranscript(roomId);
      });
    });
  }

  reasonKey(flag: RoomFlagOut): string {
    return flagReasonKey(flag.entities);
  }

  ago(flag: RoomFlagOut): { key: string; count: number } {
    return shortDuration(secondsSince(flag.created_at, this.now()) ?? 0);
  }

  // Called by the dashboard for every stream event. A snapshot means the
  // stream (re)connected: lines sent while it was down are fetched again.
  applyEvent(event: SessionEvent): void {
    const roomId = this.roomId();
    switch (event.type) {
      case 'snapshot':
        this.loadTranscript(roomId);
        break;
      case 'room':
        if (event.data.id === roomId && event.data.transcript_deleted_at) this.transcriptDeleted.set(true);
        break;
      case 'message':
        if (event.data.room_id !== roomId) return;
        this.storedMessages.update((msgs) => mergeRoomMessages(msgs, [event.data.message]));
        this.scrollToBottom();
        break;
      case 'flag':
        if (event.data.room_id !== roomId) return;
        this.flags.update((flags) => mergeRoomFlags(flags, [event.data.flag]));
        break;
    }
  }

  // Responses for a room the teacher already left are dropped. Responses are
  // merged into what the stream delivered while the fetch was in flight.
  private loadTranscript(roomId: string): void {
    const sessionId = this.session().id;
    this.sessionService.listRoomMessages(sessionId, roomId, 0).subscribe({
      next: (messages) => {
        if (roomId !== this.roomId()) return;
        this.storedMessages.update((msgs) => mergeRoomMessages(msgs, messages));
        this.scrollToBottom();
      },
      error: (err) => {
        if (roomId !== this.roomId()) return;
        if (err.status === 410) {
          this.transcriptDeleted.set(true);
          return;
        }
        console.error('Error loading transcript:', err);
        this.error.set('sessions.errors.loadFailed');
      },
    });
    this.sessionService.listRoomFlags(sessionId, roomId).subscribe({
      next: (flags) => {
        if (roomId === this.roomId()) this.flags.update((current) => mergeRoomFlags(current, flags));
      },
      error: (err) => console.error('Error loading flags:', err),
    });
  }

  private scrollToBottom(): void {
    this.cdr.detectChanges();
    requestAnimationFrame(() => {
      const container = this.messagesContainer()?.nativeElement;
      if (container) container.scrollTo({ top: container.scrollHeight, behavior: 'smooth' });
    });
  }

  handleKeyPress(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      this.send();
    }
  }

  focusComposer(): void {
    this.composer()?.nativeElement.focus();
  }

  send(): void {
    const content = this.draft().trim();
    if (!content || this.sending()) return;
    const roomId = this.roomId();
    this.sending.set(true);
    this.error.set(null);
    this.sessionService.sendTeacherMessage(this.session().id, roomId, { content }).subscribe({
      next: (message) => {
        this.sending.set(false);
        if (roomId !== this.roomId()) return;
        this.draft.set('');
        this.storedMessages.update((msgs) => mergeRoomMessages(msgs, [message]));
        this.scrollToBottom();
      },
      error: (err) => {
        console.error('Error sending teacher message:', err);
        this.sending.set(false);
        this.error.set('sessions.errors.actionFailed');
      },
    });
  }

  dismissFlag(flagId: string): void {
    this.sessionService.dismissFlag(this.session().id, this.roomId(), flagId).subscribe({
      next: (room) => {
        const stamp = new Date().toISOString();
        this.flags.update((flags) => flags.map((f) => (f.id === flagId ? { ...f, dismissed_at: stamp } : f)));
        this.roomUpdated.emit(room);
      },
      error: (err) => {
        console.error('Error dismissing flag:', err);
        this.error.set('sessions.errors.actionFailed');
      },
    });
  }
}
