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
import { RoomService } from '../../../services/sessions/room.service';
import { ChatMessage, ChatMessageRole, Citation } from '../../../interfaces/chat-i';
import {
  ROOM_EVENT_NAMES,
  RoomEvent,
  RoomMessageOut,
  RoomMessageRole,
  RoomPublicInfo,
  SessionRoomStatus,
  SupervisedSessionStatus,
} from '../../../interfaces/session-i';
import { connectEventSource, parseTaggedEvent } from '../../../core/event-source';
import { defaultHeaderLogoUrl } from '../../../core/branding-colors';
import { LocalizedSuggestions, injectInterfaceLanguage } from '../../../core/interface-language';
import { nowSignal } from '../../../core/clock';
import { isFinishFrame, readSseStream } from '../../../core/sse-stream';
import { FOLLOW_THRESHOLD_PX, isNearBottom } from '../../../core/scroll-follow';
import { PiiChoice, readPiiConfirmation } from '../../../core/pii-confirmation';
import {
  CLOCK_TICK_MS,
  CLOSING_SOON_MS,
  SSE_RETRY_MS,
  SSE_WATCHDOG_MS,
} from '../../features/sessions/sessions.constants';
import { minutesUntil, roomAccessErrorCode } from '../../features/sessions/session-format';
import {
  ChatMessageListComponent,
  StreamIndicator,
} from '../../shared/chat-message-list/chat-message-list.component';
import { LanguageSelectorComponent } from '../../shared/components/language-selector/language-selector.component';
import { ConversationMenuComponent } from '../../shared/components/conversation-menu/conversation-menu.component';

// A transcript line as shown; `seq` is null until the server has confirmed
// (stored) the message, which is how local and server copies are matched.
interface RoomChatMessage extends ChatMessage {
  seq: number | null;
}

const ROLE_FROM_SERVER: Record<RoomMessageRole, ChatMessageRole> = {
  student: 'user',
  assistant: 'assistant',
  teacher: 'teacher',
};

function fromServer(message: RoomMessageOut): RoomChatMessage {
  return {
    id: message.id,
    seq: message.seq,
    role: ROLE_FROM_SERVER[message.role],
    content: message.content,
    timestamp: new Date(message.created_at),
  };
}

// A student message the API held back because it contains personal data,
// waiting in its bubble for the student's choice. It is not stored on the
// server, so it exists only on this page until it is sent.
function isHeld(message: RoomChatMessage): boolean {
  return message.role === 'user' && !!message.piiDetected?.length && !message.piiChoice;
}

// The translatable code of a refused turn, or null for a body without one.
async function readRefusalCode(response: Response): Promise<string | null> {
  try {
    return roomAccessErrorCode({ error: await response.json() });
  } catch {
    return null;
  }
}

// The student's conversation inside a supervised room. History lives on the
// server; the page shows what the room stream delivers plus the turn in
// flight, and the banners the room state calls for.
@Component({
  selector: 'app-room-chat',
  imports: [
    FormsModule,
    TranslatePipe,
    ChatMessageListComponent,
    LanguageSelectorComponent,
    ConversationMenuComponent,
  ],
  template: `
    <div class="chat-interface room-chat">
      <div class="chat-header">
        <img [src]="headerLogoUrl()" alt="Alice" class="chat-header-logo" height="32" />
        <div class="chat-header-info">
          <h1 class="chat-title">{{ info().session_title }}</h1>
          <p class="room-chat-subtitle">
            @if (info().room_name) {
            {{ info().room_name }} ·
            }
            {{ 'room.chat.supervisedHint' | translate }}
          </p>
        </div>
        <app-conversation-menu
          [title]="info().session_title"
          [assistantLabel]="info().chatbot_name"
          [userLabel]="'chat.export.you' | translate"
          [messages]="messages()"
          [printSource]="messagesContainer"
          [exportDisabled]="isLoading() || !hasStudentMessage()"
        />
        <app-language-selector></app-language-selector>
      </div>

      <div class="chat-messages" #messagesContainer (scroll)="messageList()?.hideCitationTooltip()">
        @if (messages().length === 0) {
        <div class="chat-empty-state">
          <img [src]="info().branding?.avatar_url ?? '/icons/avatar3.png'" alt="" [class.has-custom-avatar]="!!info().branding?.avatar_url" />
          <h3>{{ 'chat.startConversation' | translate }}</h3>
          <p>{{ 'chat.askAnything' | translate }}</p>
          @if (promptSuggestions().length) {
          <div class="prompt-suggestions">
            @for (suggestion of promptSuggestions(); track suggestion) {
            <button
              type="button"
              class="suggestion-chip"
              (click)="useSuggestion(suggestion)"
              [disabled]="composerDisabled()"
            >
              {{ suggestion }}
            </button>
            }
          </div>
          }
        </div>
        } @else {
        <app-chat-message-list
          [messages]="messages()"
          [streamingMessageId]="streamingMessageId()"
          [avatarUrl]="info().branding?.avatar_url ?? '/icons/avatar3.png'"
          [hasCustomAvatar]="!!info().branding?.avatar_url"
          [previewUrl]="previewUrlBuilder"
          [indicator]="indicator()"
          piiConfirmKeys="room.piiConfirm"
          (piiMask)="sendWithPiiChoice($event, 'mask')"
          (piiKeep)="sendWithPiiChoice($event, 'keep')"
          (piiEdit)="editHeldMessage($event)"
        />
        @if (!hasStudentMessage() && promptSuggestions().length) {
        <div class="chat-empty-state opener-suggestions">
          <div class="prompt-suggestions">
            @for (suggestion of promptSuggestions(); track suggestion) {
            <button
              type="button"
              class="suggestion-chip"
              (click)="useSuggestion(suggestion)"
              [disabled]="composerDisabled()"
            >
              {{ suggestion }}
            </button>
            }
          </div>
        </div>
        }
        }
      </div>

      <div class="room-banners">
        @if (sessionStatus() === 'ended') {
        <div class="room-banner ended" role="status">
          <img src="/icons/lock.svg" alt="" width="16" height="16" />
          <span>{{ 'room.chat.ended' | translate }}</span>
        </div>
        } @else if (roomStatus() === 'closed') {
        <div class="room-banner ended" role="status">
          <img src="/icons/lock.svg" alt="" width="16" height="16" />
          <span>{{ 'room.chat.closed' | translate }}</span>
        </div>
        } @else if (roomStatus() === 'paused') {
        <div class="room-banner paused" role="status">
          <img src="/icons/pause.svg" alt="" width="16" height="16" />
          <span>{{ 'room.chat.paused' | translate }}</span>
        </div>
        } @else if (closingSoon()) {
        <div class="room-banner closing" role="status">
          <img src="/icons/clock.svg" alt="" width="16" height="16" />
          <span>{{ 'room.chat.closingSoon' | translate : { minutes: minutesLeft() } }}</span>
        </div>
        }
        @if (flagNotice() && !flagNoticeDismissed()) {
        <div class="room-banner flagged" role="status">
          <img src="/icons/alert-triangle.svg" alt="" width="16" height="16" />
          <span>{{ 'room.flagged.notice' | translate }}</span>
          <button type="button" class="banner-dismiss" (click)="flagNoticeDismissed.set(true)" [attr.aria-label]="'chat.dismiss' | translate">✕</button>
        </div>
        }
        @if (sendError()) {
        <div class="room-banner error" role="alert">
          <img src="/icons/x-circle.svg" alt="" width="16" height="16" />
          <span>{{ sendError() | translate }}</span>
        </div>
        }
      </div>

      <div class="chat-input-container" [class.focus]="isInputFocused()">
        <div class="chat-input-wrapper">
          <textarea
            class="chat-input"
            [(ngModel)]="userInput"
            (keypress)="handleKeyPress($event)"
            (focus)="isInputFocused.set(true)"
            (blur)="isInputFocused.set(false)"
            [placeholder]="composerPlaceholderKey() | translate"
            [disabled]="composerDisabled()"
            rows="1"
            enterkeyhint="send"
          ></textarea>
          <button
            class="btn btn-primary btn-send"
            (click)="sendMessage()"
            [disabled]="!userInput().trim() || isLoading() || composerDisabled() || hasHeldMessage()"
            type="button"
            [attr.aria-label]="'chat.submit' | translate"
          >
            <span class="send-icon" aria-hidden="true"></span>
          </button>
        </div>
      </div>
      <p class="disclaimer">{{ 'chat.aiDisclaimer' | translate }}</p>
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RoomChatComponent {
  private roomService = inject(RoomService);
  private cdr = inject(ChangeDetectorRef);
  private messagesContainer = viewChild<ElementRef<HTMLElement>>('messagesContainer');
  messageList = viewChild(ChatMessageListComponent);

  joinCode = input.required<string>();
  info = input.required<RoomPublicInfo>();
  initialMessages = input.required<RoomMessageOut[]>();
  // The teacher detached this device; the page returns to the gate.
  accessRevoked = output<void>();

  messages = signal<RoomChatMessage[]>([]);
  // The transcript may open with the chatbot's question; starter questions
  // and the export wait for the student's first message.
  // The chatbot's header logo, or the default one for its header colour.
  headerLogoUrl = computed(
    () =>
      this.info().branding?.header_logo_url ??
      defaultHeaderLogoUrl(this.info().branding?.header_color ?? null)
  );
  hasStudentMessage = computed(() => this.messages().some((m) => m.role === 'user'));
  roomStatus = signal<SessionRoomStatus>('open');
  sessionStatus = signal<SupervisedSessionStatus>('active');
  endsAt = signal<string>('');
  // follows the dashboard: the teacher may change them while the room is open
  private localizedSuggestions = signal<LocalizedSuggestions>({});
  private language = injectInterfaceLanguage();
  // the version of the student's interface language; none when it has none
  promptSuggestions = computed(() => this.localizedSuggestions()[this.language()] ?? []);

  userInput = signal('');
  isLoading = signal(false);
  streamStarted = signal(false);
  isInputFocused = signal(false);
  // A message of this conversation was flagged; the notice is non-punitive
  // and the student keeps working. Only for messages the student was not
  // asked about (IBANs, card numbers, matricules): the prompt already says
  // the teacher is told.
  flagNotice = signal(false);
  flagNoticeDismissed = signal(false);
  // translation key of the last failed send
  sendError = signal<string | null>(null);
  // A message the API held back because it contains personal data, waiting
  // in its bubble for the student to mask it, send it as is, or edit it.
  // Nothing else can be sent meanwhile.
  readonly hasHeldMessage = computed(() => this.messages().some(isHeld));

  private currentAssistantMessageId: string | null = null;
  // One follow-scroll per animation frame, however many chunks arrive.
  private followPending = false;

  readonly now = nowSignal(CLOCK_TICK_MS);
  readonly minutesLeft = computed(() => minutesUntil(this.endsAt(), this.now()));
  readonly closingSoon = computed(() => {
    if (!this.endsAt()) return false;
    const left = Date.parse(this.endsAt()) - this.now();
    return left > 0 && left <= CLOSING_SOON_MS;
  });
  // a closed room or an ended session never changes again
  readonly finished = computed(() => this.roomStatus() === 'closed' || this.sessionStatus() === 'ended');
  readonly composerDisabled = computed(
    () => this.roomStatus() !== 'open' || this.sessionStatus() === 'ended'
  );
  // a paused room may take messages again, a finished one never will
  readonly composerPlaceholderKey = computed(() => {
    if (this.finished()) return 'room.chat.composerFinished';
    return this.composerDisabled() ? 'room.chat.composerDisabled' : 'chat.typeMessage';
  });
  readonly streamingMessageId = computed(() => {
    const msgs = this.messages();
    const last = msgs[msgs.length - 1];
    return this.isLoading() && last?.role === 'assistant' && last.seq === null ? last.id : null;
  });
  readonly indicator = computed<StreamIndicator>(() => {
    if (!this.isLoading()) return 'none';
    if (!this.streamStarted()) return 'searching';
    return this.streamingMessageId() === null ? 'thinking' : 'none';
  });

  previewUrlBuilder = (fileId: string | null): string =>
    this.roomService.previewUrl(this.joinCode(), fileId);

  // The stream stops once nothing can change any more, instead of
  // reconnecting to a server that ends it right after the snapshot.
  private events = connectEventSource<RoomEvent>(
    () => (this.finished() ? null : this.roomService.eventsUrl(this.joinCode())),
    ROOM_EVENT_NAMES,
    parseTaggedEvent,
    (event) => this.applyEvent(event),
    SSE_WATCHDOG_MS,
    SSE_RETRY_MS
  );

  constructor() {
    effect(() => {
      const info = this.info();
      untracked(() => {
        this.roomStatus.set(info.status);
        this.sessionStatus.set(info.session_status);
        this.endsAt.set(info.ends_at);
        this.localizedSuggestions.set(info.prompt_suggestions);
      });
    });
    effect(() => {
      const initial = this.initialMessages();
      untracked(() => {
        this.messages.set(initial.map(fromServer));
        this.scrollToBottom('auto');
      });
    });
  }

  private applyEvent(event: RoomEvent): void {
    switch (event.type) {
      case 'snapshot':
        this.roomStatus.set(event.data.room.status);
        this.sessionStatus.set(event.data.room.session_status);
        this.endsAt.set(event.data.room.ends_at);
        this.localizedSuggestions.set(event.data.room.prompt_suggestions);
        if (this.isLoading()) {
          // Keep the turn in flight, but take every stored line it lacks (a
          // teacher message sent while the stream was down).
          event.data.messages.forEach((message) => this.mergeServerMessage(message));
        } else {
          // The snapshot lacks a held message (never stored); it stays last.
          const held = this.messages().filter(isHeld);
          this.messages.set([...event.data.messages.map(fromServer), ...held]);
          this.scrollToBottom('auto');
        }
        break;
      case 'message':
        this.mergeServerMessage(event.data.message);
        break;
      case 'room':
        this.roomStatus.set(event.data.status);
        this.sessionStatus.set(event.data.session_status);
        this.endsAt.set(event.data.ends_at);
        this.localizedSuggestions.set(event.data.prompt_suggestions);
        break;
      case 'flag':
        if (this.messages().find((m) => m.seq === event.data.message_seq)?.piiChoice) break;
        this.flagNotice.set(true);
        this.flagNoticeDismissed.set(false);
        break;
      case 'access_revoked':
        this.accessRevoked.emit();
        break;
    }
  }

  // A stored line arriving over the stream is either the server copy of a
  // message this page already shows (the student's own words, or the answer
  // just streamed, both still without a seq) or something new (a teacher
  // message, or a line typed on another tab). The local copy is kept: the
  // answer streamed with the student's words restored, and the student's
  // own line also shows the stored text when the filter masked words in it.
  private mergeServerMessage(incoming: RoomMessageOut): void {
    const role = ROLE_FROM_SERVER[incoming.role];
    const msgs = this.messages();
    if (msgs.some((m) => m.id === incoming.id)) return;
    // A failed answer (it carries a notice) is never stored, so no server
    // line can be its copy.
    const pending = msgs.findIndex((m) => m.seq === null && m.role === role && !m.notice);
    if (pending >= 0 && role !== 'teacher') {
      if (msgs[pending].id === this.currentAssistantMessageId) {
        this.currentAssistantMessageId = incoming.id;
      }
      const sentContent =
        role === 'user' && incoming.content !== msgs[pending].content ? incoming.content : undefined;
      this.messages.set(
        msgs.map((m, i) =>
          i === pending ? { ...m, id: incoming.id, seq: incoming.seq, sentContent } : m
        )
      );
    } else {
      this.messages.set([...msgs, fromServer(incoming)]);
    }
    this.scrollToBottom('smooth');
  }

  private scrollToBottom(behavior: ScrollBehavior): void {
    this.cdr.detectChanges();
    requestAnimationFrame(() => {
      const container = this.messagesContainer()?.nativeElement;
      if (container) {
        container.scrollTo({ top: container.scrollHeight, behavior });
      }
    });
  }

  // Keeps the newest line of the answer in view, but only while the student
  // is at the bottom: someone who scrolled up to reread is left there.
  private followAnswer(): void {
    const container = this.messagesContainer()?.nativeElement;
    if (!container || this.followPending || !isNearBottom(container, FOLLOW_THRESHOLD_PX)) return;
    this.followPending = true;
    requestAnimationFrame(() => {
      this.followPending = false;
      this.cdr.detectChanges();
      container.scrollTop = container.scrollHeight;
    });
  }

  useSuggestion(text: string): void {
    this.userInput.set(text);
    this.sendMessage();
  }

  handleKeyPress(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      this.sendMessage();
    }
  }

  sendMessage(): void {
    const content = this.userInput().trim();
    if (!content || this.isLoading() || this.composerDisabled() || this.hasHeldMessage()) return;
    const message: RoomChatMessage = {
      id: `local-user-${Date.now()}`,
      seq: null,
      role: 'user',
      content,
      timestamp: new Date(),
    };
    this.messages.update((msgs) => [...msgs, message]);
    this.userInput.set('');
    this.submit(message);
  }

  // Answer from the bubble of a held-back message: send it again with the choice.
  sendWithPiiChoice(messageId: string, choice: PiiChoice): void {
    const held = this.messages().find((m) => m.id === messageId);
    if (!held || this.isLoading() || this.composerDisabled()) return;
    const message: RoomChatMessage = { ...held, piiChoice: choice };
    this.messages.update((msgs) => msgs.map((m) => (m.id === messageId ? message : m)));
    this.submit(message);
  }

  // The student wants to rewrite a held-back message: it goes back to the input.
  editHeldMessage(messageId: string): void {
    const held = this.messages().find((m) => m.id === messageId);
    if (!held) return;
    this.messages.update((msgs) => msgs.filter((m) => m.id !== messageId));
    this.userInput.set(held.content);
  }

  // Sends `message`, already in the list as a local (seq-less) copy.
  private submit(message: RoomChatMessage): void {
    this.sendError.set(null);
    this.isLoading.set(true);
    this.streamStarted.set(false);
    this.currentAssistantMessageId = `local-assistant-${Date.now()}`;
    this.scrollToBottom('smooth');
    this.streamAnswer(message);
  }

  private async streamAnswer(message: RoomChatMessage): Promise<void> {
    let response: Response;
    try {
      response = await fetch(this.roomService.streamUrl(this.joinCode()), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ content: message.content, pii_choice: message.piiChoice ?? null }),
      });
    } catch (error) {
      // No answer at all (offline, connection dropped): the message most
      // likely never reached the server, so it goes back to the composer.
      console.error('Room stream request failed:', { joinCode: this.joinCode(), error });
      this.isLoading.set(false);
      this.returnToComposer(message);
      this.sendError.set('room.chat.errors.network');
      return;
    }

    try {
      const detected = await readPiiConfirmation(response);
      if (detected) {
        // not sent: the bubble asks the student what to do with the detected words
        this.isLoading.set(false);
        this.messages.update((msgs) =>
          msgs.map((m) => (m.id === message.id ? { ...m, piiDetected: detected } : m))
        );
        this.cdr.detectChanges();
        requestAnimationFrame(() => this.messageList()?.focusPiiPrompt());
        return;
      }

      if (!response.ok) {
        await this.handleRefusal(response, message);
        return;
      }

      let failed = false;
      let finished = false;
      const end = await readSseStream(response, (frame) => {
        if (failed) return;
        if (frame.error) {
          console.error('Room stream error event:', frame.error);
          this.failAssistantMessage('chat.errorProcessing');
          failed = true;
          return;
        }
        if (frame.flag) {
          if (!message.piiChoice) {
            this.flagNotice.set(true);
            this.flagNoticeDismissed.set(false);
          }
          return;
        }
        if (frame.citations) {
          this.setCitations(frame.citations);
          return;
        }
        const choice = frame.choices?.[0];
        if (choice?.delta) this.streamStarted.set(true);
        if (choice?.delta?.content) {
          this.appendToAssistantMessage(choice.delta.content);
          this.followAnswer();
        }
        if (isFinishFrame(frame)) finished = true;
      });
      if (failed) return;
      // A 200 whose body stopped before the model finished is a failure,
      // not a complete answer.
      if (!finished && !end.doneMarker) {
        console.error('Room stream ended before the answer was complete', { joinCode: this.joinCode() });
        this.failAssistantMessage('chat.errorInterrupted');
        return;
      }
      this.isLoading.set(false);
    } catch (error) {
      console.error('Error streaming room answer:', error);
      this.failAssistantMessage('chat.errorProcessing');
    }
  }

  // A refused turn: the room changed under us, the filter is down, or the
  // device was detached. Statuses come from the body's code, never from 401.
  private async handleRefusal(response: Response, message: RoomChatMessage): Promise<void> {
    this.isLoading.set(false);
    this.returnToComposer(message);
    if (response.status === 429) {
      this.sendError.set('chat.errorRateLimited');
      return;
    }
    const code = await readRefusalCode(response);
    if (code === 'room_access_revoked') {
      this.accessRevoked.emit();
      return;
    }
    if (code === 'room_paused') this.roomStatus.set('paused');
    if (code === 'room_closed') this.roomStatus.set('closed');
    if (code === 'session_ended') this.sessionStatus.set('ended');
    this.sendError.set(`room.chat.errors.${code ?? 'failed'}`);
  }

  // The student's message was not accepted: drop the local copy and put its
  // text back in the composer, ahead of anything typed since.
  private returnToComposer(message: RoomChatMessage): void {
    this.messages.update((msgs) => msgs.filter((m) => !(m.seq === null && m.role === 'user')));
    this.userInput.update((typed) => (typed.trim() ? `${message.content}\n${typed}` : message.content));
  }

  // Ends the turn with a notice under the answer. A partial answer is kept:
  // replacing it would discard text the student has already read.
  private failAssistantMessage(noticeKey: string): void {
    this.isLoading.set(false);
    const id = this.currentAssistantMessageId;
    if (!id) return;
    this.messages.update((msgs) =>
      msgs.some((m) => m.id === id)
        ? msgs.map((m) => (m.id === id ? { ...m, notice: noticeKey } : m))
        : [...msgs, { id, seq: null, role: 'assistant', content: '', timestamp: new Date(), notice: noticeKey }]
    );
    this.scrollToBottom('smooth');
  }

  private setCitations(citations: Citation[]): void {
    const id = this.currentAssistantMessageId;
    if (!id) return;
    this.messages.update((msgs) => msgs.map((m) => (m.id === id ? { ...m, citations } : m)));
  }

  private upsertAssistantMessage(content: string): void {
    const id = this.currentAssistantMessageId;
    if (!id) return;
    this.messages.update((msgs) =>
      msgs.some((m) => m.id === id)
        ? msgs.map((m) => (m.id === id ? { ...m, content } : m))
        : [...msgs, { id, seq: null, role: 'assistant', content, timestamp: new Date() }]
    );
  }

  private appendToAssistantMessage(chunk: string): void {
    const id = this.currentAssistantMessageId;
    if (!id) return;
    const existing = this.messages().find((m) => m.id === id);
    this.upsertAssistantMessage((existing?.content ?? '') + chunk);
  }
}
