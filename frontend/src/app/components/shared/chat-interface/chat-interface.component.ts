import {
  afterNextRender,
  Component,
  signal,
  input,
  computed,
  effect,
  ChangeDetectionStrategy,
  ViewChild,
  ElementRef,
  ChangeDetectorRef,
  DestroyRef,
  inject,
  viewChild,
} from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Router } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import { MenuItem } from '@angular/aria/menu';
import { firstValueFrom } from 'rxjs';
import { environment } from '../../../../environments/environment';
import { ChatbotPersonaType } from '../../../interfaces/chatbot-i';
import { ChatMessage } from '../../../interfaces/chat-i';
import { isFinishFrame, readSseStream } from '../../../core/sse-stream';
import { FOLLOW_THRESHOLD_PX, isNearBottom } from '../../../core/scroll-follow';
import { refreshSession } from '../../../interceptors/auth.interceptor';
import { AuthService } from '../../../services/core/auth.service';
import { PiiChoice, readPiiConfirmation } from '../../../core/pii-confirmation';
import { isNoContentRefusal } from '../../../core/chat-no-content';
import { personaAvatarUrl } from '../../../core/persona-avatar';
import { brandingColorStyle, defaultHeaderLogoUrl } from '../../../core/branding-colors';
import { LanguageSelectorComponent } from '../components/language-selector/language-selector.component';
import { ConversationMenuComponent } from '../components/conversation-menu/conversation-menu.component';
import {
  ChatMessageListComponent,
  StreamIndicator,
} from '../chat-message-list/chat-message-list.component';

// Notices of failed answers that a retry may fix.
const RETRYABLE_NOTICES: ReadonlySet<string> = new Set([
  'chat.errorProcessing',
  'chat.errorInterrupted',
  'chat.errorRateLimited',
]);

// One conversation turn as the chat stream endpoint takes it.
interface ApiChatMessage {
  role: string;
  content: string;
  pii_choice: PiiChoice | null;
}

@Component({
  selector: 'app-chat-interface',
  imports: [
    FormsModule,
    TranslatePipe,
    LanguageSelectorComponent,
    ChatMessageListComponent,
    ConversationMenuComponent,
    MenuItem,
  ],
  template: `
    <div
      class="chat-interface"
      [class.compact]="compact()"
      [style]="brandingStyle()"
    >
      <!-- also in the editor preview (compact), so the owner sees the logo -->
      <div class="chat-header">
        <img
          [src]="effectiveHeaderLogoUrl()"
          alt="Alice"
          class="chat-header-logo"
          height="32"
        />
        <div class="chat-header-info">
          <h1 class="chat-title">{{ chatbotName() }}</h1>
        </div>
        <app-conversation-menu
          [title]="chatbotName()"
          [assistantLabel]="chatbotName()"
          [userLabel]="'chat.export.you' | translate"
          [messages]="displayMessages()"
          [printSource]="messagesContainer"
          [exportDisabled]="isLoading() || messages().length === 0"
          (itemSelected)="onMenuItem($event)"
        >
          <ng-template #extraItems>
            <div ngMenuItem value="clear" class="has-icon danger" [disabled]="isLoading() || messages().length === 0">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                <path d="M3 6h18"/>
                <path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/>
                <path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>
              </svg>
              {{ 'chat.clearConversation' | translate }}
            </div>
          </ng-template>
        </app-conversation-menu>
        <!-- the editor already has the app's language selector -->
        @if (!compact()) {
        <app-language-selector></app-language-selector>
        }
      </div>

      <div class="chat-messages" #messagesContainer (scroll)="messageList()?.hideCitationTooltip()">
        @if (displayMessages().length === 0) {
        <div class="chat-empty-state">
          <img
            [src]="effectiveAvatarUrl()"
            alt="Chat"
            [class.has-custom-avatar]="hasCustomAvatar()"
          />
          <h3>{{ 'chat.startConversation' | translate }}</h3>
          <p>{{ 'chat.askAnything' | translate }}</p>
          @if (promptSuggestions().length) {
          <div class="prompt-suggestions">
            @for (suggestion of promptSuggestions(); track suggestion) {
            <button class="suggestion-chip" (click)="useSuggestion(suggestion)">
              {{ suggestion }}
            </button>
            }
          </div>
          }
        </div>
        } @else {
        <app-chat-message-list
          [messages]="displayMessages()"
          [streamingMessageId]="streamingMessageId()"
          [avatarUrl]="effectiveAvatarUrl()"
          [hasCustomAvatar]="hasCustomAvatar()"
          [citationTarget]="citationTarget()"
          [previewUrl]="previewUrlBuilder"
          [indicator]="indicator()"
          (piiMask)="sendWithPiiChoice($event, 'mask')"
          (piiKeep)="sendWithPiiChoice($event, 'keep')"
          (piiEdit)="editHeldMessage($event)"
          [retryMessageId]="retryMessageId()"
          (retry)="retryAnswer($event)"
        />
        @if (messages().length === 0 && promptSuggestions().length) {
        <div class="chat-empty-state opener-suggestions">
          <div class="prompt-suggestions">
            @for (suggestion of promptSuggestions(); track suggestion) {
            <button class="suggestion-chip" (click)="useSuggestion(suggestion)">
              {{ suggestion }}
            </button>
            }
          </div>
        </div>
        }
        }
      </div>

      @if (piiFiltered() && !piiWarningDismissed()) {
      <div class="pii-warning" role="status">
        <span class="pii-warning-icon" aria-hidden="true"></span>
        <span class="pii-warning-text">{{ 'chat.piiFilterWarning' | translate }}</span>
        <button
          type="button"
          class="pii-warning-dismiss"
          (click)="dismissPiiWarning()"
          [attr.aria-label]="'chat.dismiss' | translate"
        >
          ✕
        </button>
      </div>
      }

      <div class="chat-input-container" [class.focus]="isInputFocused()">
        <div class="chat-input-wrapper">
          <textarea
            #composer
            class="chat-input"
            [(ngModel)]="userInput"
            (keypress)="handleKeyPress($event)"
            (focus)="isInputFocused.set(true)"
            (blur)="isInputFocused.set(false)"
            [placeholder]="'chat.typeMessage' | translate"
            [attr.aria-label]="'chat.typeMessage' | translate"
            rows="1"
            enterkeyhint="send"
          ></textarea>
          <!-- While an answer streams, Send becomes Stop -->
          @if (isLoading()) {
          <button
            class="btn btn-primary btn-send"
            (click)="stopAnswer()"
            type="button"
            [attr.aria-label]="'chat.stopAnswer' | translate"
            [title]="'chat.stopAnswer' | translate"
          >
            <span class="stop-icon" aria-hidden="true"></span>
          </button>
          } @else {
          <button
            class="btn btn-primary btn-send"
            (click)="sendMessage()"
            [disabled]="!userInput().trim() || hasHeldMessage()"
            type="button"
            [attr.aria-label]="'chat.send' | translate"
          >
            <span class="send-icon" aria-hidden="true"></span>
          </button>
          }
        </div>
      </div>
      <p class="disclaimer">
        {{ 'chat.aiDisclaimer' | translate }}
      </p>
    </div>
  `,
  styleUrl: './chat-interface.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChatInterfaceComponent {
  private cdr = inject(ChangeDetectorRef);
  private http = inject(HttpClient);
  private authService = inject(AuthService);
  private router = inject(Router);
  @ViewChild('messagesContainer') private messagesContainer!: ElementRef;
  messageList = viewChild(ChatMessageListComponent);
  private composer = viewChild<ElementRef<HTMLTextAreaElement>>('composer');

  // The answer request in flight; Stop and leaving the page abort it, so the
  // server stops generating.
  private activeRequest: AbortController | null = null;
  // One follow-scroll per animation frame, however many chunks arrive.
  private followPending = false;

  // Bumps when the on-disk message schema changes, discard older payloads.
  private static readonly STORAGE_VERSION = 1;
  private historyLoaded = false;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.activeRequest?.abort());

    // The chat page opens with the composer focused so the user can type
    // right away. The editor preview (compact) leaves focus on the edit form.
    // preventScroll keeps a host page from jumping to an embedded chat.
    afterNextRender(() => {
      if (this.compact()) return;
      this.composer()?.nativeElement.focus({ preventScroll: true });
    });

    effect(() => {
      const id = this.chatbotId();
      if (!id) return;
      if (!this.persistSession()) {
        // Drop any history written under a previous "persist on" setting.
        try {
          localStorage.removeItem(this.storageKey(id));
        } catch (err) {
          console.warn('Failed to clear chat history:', err);
        }
        return;
      }
      if (this.compact() || this.historyLoaded) return;
      this.historyLoaded = true;
      this.loadMessagesFromStorage(id);
    });

    effect(() => {
      const msgs = this.messages();
      const id = this.chatbotId();
      if (!id || this.compact() || !this.persistSession() || !this.historyLoaded) {
        return;
      }
      if (this.isLoading()) return;
      this.saveMessagesToStorage(id, msgs);
    });
  }

  private storageKey(id: string): string {
    return `chatbot_${id}_messages`;
  }

  private loadMessagesFromStorage(id: string): void {
    try {
      const raw = localStorage.getItem(this.storageKey(id));
      if (!raw) return;
      const parsed = JSON.parse(raw) as {
        version: number;
        messages: ChatMessage[];
      };
      if (parsed?.version !== ChatInterfaceComponent.STORAGE_VERSION) return;
      const revived = parsed.messages.map((m) => ({
        ...m,
        timestamp: new Date(m.timestamp),
      }));
      this.messages.set(revived);
      // Jump to the latest message after restoring history on reload.
      this.scrollToBottom('auto');
    } catch (err) {
      console.warn('Failed to load chat history:', err);
    }
  }

  private saveMessagesToStorage(id: string, msgs: ChatMessage[]): void {
    try {
      if (msgs.length === 0) {
        localStorage.removeItem(this.storageKey(id));
        return;
      }
      const payload = {
        version: ChatInterfaceComponent.STORAGE_VERSION,
        // Debug chunks are transient owner/admin-only data; never persist them.
        messages: msgs.map(
          (msg): Omit<ChatMessage, 'debugChunks'> => ({
            id: msg.id,
            role: msg.role,
            content: msg.content,
            sentContent: msg.sentContent,
            timestamp: msg.timestamp,
            citations: msg.citations,
            piiDetected: msg.piiDetected,
            piiChoice: msg.piiChoice,
            notice: msg.notice,
          })
        ),
      };
      localStorage.setItem(this.storageKey(id), JSON.stringify(payload));
    } catch (err) {
      console.warn('Failed to save chat history:', err);
    }
  }

  // Extra item of the conversation menu, after its export ones.
  onMenuItem(value: string): void {
    if (value !== 'clear') {
      throw new Error(`Chat menu: unknown item "${value}"`);
    }
    this.onClearMessages();
  }

  onClearMessages(): void {
    this.messages.set([]);
    this.piiFiltered.set(false);
    this.piiWarningDismissed.set(false);
    // the preview keeps no history: leave the public chat's saved one alone
    if (this.compact()) return;
    try {
      localStorage.removeItem(this.storageKey(this.chatbotId()));
    } catch (err) {
      console.warn('Failed to clear chat history:', err);
    }
  }

  chatbotId = input.required<string>();
  chatbotName = input<string>('AI Assistant');
  compact = input<boolean>(false);
  chatbotPassword = input<string | null>(null);
  personaType = input<ChatbotPersonaType>('assistant');
  promptSuggestions = input<string[]>([]);
  // Asked by the chatbot before the user writes anything; null for none.
  openingQuestion = input.required<string | null>();
  // Falls back to the persona's bundled avatar when null/undefined.
  avatarUrl = input<string | null>(null);
  // Owner-set branding. Null values fall back to the default look.
  accentColor = input<string | null>(null);
  headerColor = input<string | null>(null);
  brandingStyle = computed(() =>
    brandingColorStyle(this.accentColor(), this.headerColor())
  );
  headerLogoUrl = input<string | null>(null);
  // When false, conversation is in-memory only and wiped on reload.
  persistSession = input<boolean>(false);
  // Where citation links open. '_parent' breaks out of an iframe to the host
  // page; '_blank' (default) opens a new tab.
  citationTarget = input<string>('_blank');
  // Opt-in to the owner/admin retrieved-chunks debug panel. Only the editor's
  // preview window enables it; the backend still verifies owner/admin rights.
  showDebugChunks = input<boolean>(false);

  effectiveAvatarUrl = computed(
    () => this.avatarUrl() ?? personaAvatarUrl(this.personaType()),
  );

  // Falls back to the default product logo for the header colour when no
  // custom header logo is set.
  effectiveHeaderLogoUrl = computed(
    () => this.headerLogoUrl() ?? defaultHeaderLogoUrl(this.headerColor()),
  );

  // Custom uploads are square photos (cover-cropped); persona PNGs are
  // tall portraits that need oversize-and-offset framing.
  hasCustomAvatar = computed(() => !!this.avatarUrl());

  messages = signal<ChatMessage[]>([]);

  // The opening question is derived from the chatbot, never stored with the
  // conversation, so clearing or reloading always starts with it again.
  private readonly openedAt = new Date();
  displayMessages = computed<ChatMessage[]>(() => {
    const question = this.openingQuestion();
    if (!question) return this.messages();
    const opener: ChatMessage = {
      id: 'opening-question',
      role: 'assistant',
      content: question,
      timestamp: this.openedAt,
    };
    return [opener, ...this.messages()];
  });

  // The last answer, when it failed for a reason worth retrying (a server
  // error, a cut stream, the rate limit). Refusals a retry cannot fix (login,
  // access, no content) and a stopped answer offer none.
  retryMessageId = computed<string | null>(() => {
    if (this.isLoading()) return null;
    const last = this.messages().at(-1);
    if (last?.role !== 'assistant' || !last.notice) return null;
    return RETRYABLE_NOTICES.has(last.notice) ? last.id : null;
  });

  userInput = signal<string>('');
  isLoading = signal<boolean>(false);
  // Flips true once the first stream chunk arrives (even an empty content
  // delta). Separates the pre-stream phase (request sent, server retrieving)
  // from the thinking phase (model generating, empty deltas streaming).
  streamStarted = signal<boolean>(false);
  isInputFocused = signal<boolean>(false);
  // True once the PII filter masked personal data in a message the user was
  // not asked about (IBANs, card numbers, matricules); drives the "don't
  // share personal info" warning. A message the user chose to mask shows its
  // placeholders in the bubble instead.
  piiFiltered = signal<boolean>(false);
  piiWarningDismissed = signal<boolean>(false);
  // A message the API held back because it contains personal data, waiting
  // in its bubble for the user to mask it, send it as is, or edit it. Nothing
  // else can be sent meanwhile.
  hasHeldMessage = computed(() =>
    this.messages().some((m) => m.role === 'user' && !!m.piiDetected?.length && !m.piiChoice)
  );

  hasStreamingMessage = computed(() => {
    const msgs = this.messages();
    if (msgs.length === 0) return false;
    const lastMessage = msgs[msgs.length - 1];
    return lastMessage.role === 'assistant' && this.isLoading();
  });

  // The assistant message still being generated: the last one, while loading.
  streamingMessageId = computed(() => {
    const msgs = this.messages();
    return this.hasStreamingMessage() ? msgs[msgs.length - 1].id : null;
  });

  // Request sent, but no stream chunk has arrived yet: the server is
  // retrieving context (embed query, Qdrant search, prompt build).
  showSearchingIndicator = computed(() => {
    return this.isLoading() && !this.streamStarted();
  });

  // Stream has started (chunks arriving) but no answer token yet: the model
  // is reasoning, emitting empty content deltas.
  showThinkingIndicator = computed(() => {
    return (
      this.isLoading() && this.streamStarted() && !this.hasStreamingMessage()
    );
  });

  indicator = computed<StreamIndicator>(() => {
    if (this.showSearchingIndicator()) return 'searching';
    if (this.showThinkingIndicator()) return 'thinking';
    return 'none';
  });

  getPreviewUrlByFileId(fileId: string | null): string {
    if (!fileId) return '#';
    const chatbotId = this.chatbotId();
    const password = this.chatbotPassword();
    const passwordParam = password ? `?password=${encodeURIComponent(password)}` : '';
    return `${environment.apiBaseUrl}/chatbots/${chatbotId}/files/${fileId}/preview${passwordParam}`;
  }

  // Bound as a value so the message list can call it without losing `this`.
  previewUrlBuilder = (fileId: string | null): string => this.getPreviewUrlByFileId(fileId);

  private scrollToBottom(behavior: ScrollBehavior = 'smooth'): void {
    this.cdr.detectChanges();
    requestAnimationFrame(() => {
      try {
        const container = this.messagesContainer?.nativeElement;
        if (container) {
          container.scrollTo({
            top: container.scrollHeight,
            behavior,
          });
        }
      } catch (err) {
        console.error('Error scrolling to bottom:', err);
      }
    });
  }

  // Keeps the newest line of the answer in view, but only while the reader is
  // at the bottom: someone who scrolled up to reread is left where they are.
  private followAnswer(): void {
    const container: HTMLElement | undefined = this.messagesContainer?.nativeElement;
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

  sendMessage(): void {
    const input = this.userInput().trim();
    if (!input || this.isLoading() || this.hasHeldMessage()) return;

    const userMessage: ChatMessage = {
      id: `user-${Date.now()}`,
      role: 'user',
      content: input,
      timestamp: new Date(),
    };
    this.messages.update((msgs) => [...msgs, userMessage]);
    this.userInput.set('');
    this.submit(userMessage);
    // the Send button (or a suggestion chip) that had focus is gone now
    this.composer()?.nativeElement.focus();
  }

  // Stops the answer being generated; the text received so far stays.
  stopAnswer(): void {
    this.activeRequest?.abort();
  }

  // Answer from the bubble of a held-back message: send it again with the choice.
  sendWithPiiChoice(messageId: string, choice: PiiChoice): void {
    const held = this.messages().find((m) => m.id === messageId);
    if (!held || this.isLoading()) return;
    const userMessage: ChatMessage = { ...held, piiChoice: choice };
    this.messages.update((msgs) => msgs.map((m) => (m.id === messageId ? userMessage : m)));
    this.submit(userMessage);
  }

  // Asks again for the failed answer `assistantId`: it is removed, partial
  // text included, and the user message before it is sent again.
  retryAnswer(assistantId: string): void {
    if (assistantId !== this.retryMessageId()) return;
    const msgs = this.messages();
    const userMessage = msgs.at(-2);
    if (userMessage?.role !== 'user') return;
    this.messages.set(msgs.slice(0, -1));
    this.submit(userMessage);
  }

  // The user wants to rewrite a held-back message: it goes back to the input.
  editHeldMessage(messageId: string): void {
    const held = this.messages().find((m) => m.id === messageId);
    if (!held) return;
    this.messages.update((msgs) => msgs.filter((m) => m.id !== messageId));
    this.userInput.set(held.content);
  }

  // Sends the conversation ending with `userMessage`, already in the list.
  private submit(userMessage: ChatMessage): void {
    this.isLoading.set(true);
    this.streamStarted.set(false);
    this.scrollToBottom();

    // The opening question travels as the chatbot's first turn so the LLM
    // knows what the user is answering. Each user message carries its PII
    // choice so earlier answers keep applying. A failed answer with no text
    // (only a notice) is not a turn the AI took, so it is left out.
    const apiMessages: ApiChatMessage[] = this.displayMessages()
      .filter((msg) => !(msg.role === 'assistant' && msg.notice && !msg.content))
      .map((msg) => ({
        role: msg.role,
        content: msg.content,
        pii_choice: msg.piiChoice ?? null,
      }));

    const request = new AbortController();
    this.activeRequest = request;
    this.streamChatResponse(apiMessages, userMessage, `assistant-${Date.now()}`, request);
  }

  private postChat(messages: ApiChatMessage[], signal: AbortSignal): Promise<Response> {
    const url = `${environment.apiBaseUrl}/chatbots/${this.chatbotId()}/chat/stream`;
    const password = this.chatbotPassword();
    const requestBody: {
      messages: ApiChatMessage[];
      password?: string;
      debug?: boolean;
    } = { messages };
    if (password) requestBody.password = password;
    if (this.showDebugChunks()) requestBody.debug = true;
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify(requestBody),
      signal,
    });
  }

  // Streams one answer into the message `assistantId`. Everything about the
  // request is local to this call, so a late frame can never land on another
  // answer. Loading ends when this request's body ends: the citations frame
  // comes after the model's last token.
  private async streamChatResponse(
    messages: ApiChatMessage[],
    userMessage: ChatMessage,
    assistantId: string,
    request: AbortController
  ): Promise<void> {
    let finished = false;
    try {
      let response = await this.postChat(messages, request.signal);

      // The stream uses fetch(), which the HTTP interceptor does not see: an
      // expired login is refreshed here, once, then the request retried.
      if (response.status === 401) {
        try {
          await firstValueFrom(refreshSession(this.http, this.authService, this.router));
        } catch (refreshError) {
          console.error('Chat stream: login refresh failed', { chatbotId: this.chatbotId(), refreshError });
          this.failAssistantMessage(assistantId, 'chat.errorSessionExpired');
          return;
        }
        response = await this.postChat(messages, request.signal);
      }

      if (response.status === 401) {
        this.failAssistantMessage(assistantId, 'chat.errorSessionExpired');
        return;
      }
      // private chatbot without access, chatbot disabled, wrong password
      if (response.status === 403) {
        this.failAssistantMessage(assistantId, 'chat.errorAccessDenied');
        return;
      }
      if (response.status === 429) {
        this.failAssistantMessage(assistantId, 'chat.errorRateLimited');
        return;
      }
      if (await isNoContentRefusal(response)) {
        this.failAssistantMessage(assistantId, 'chat.errorNoContent');
        return;
      }

      const detected = await readPiiConfirmation(response);
      if (detected) {
        // not sent: the bubble asks the user what to do with the detected words
        this.isLoading.set(false);
        this.messages.update((msgs) =>
          msgs.map((m) => (m.id === userMessage.id ? { ...m, piiDetected: detected } : m))
        );
        this.cdr.detectChanges();
        requestAnimationFrame(() => this.messageList()?.focusPiiPrompt());
        return;
      }

      if (!response.ok) {
        throw new Error(`Chat stream refused with HTTP ${response.status}`);
      }

      let failed = false;
      const end = await readSseStream(response, (frame) => {
        if (failed) return;

        if (frame.error) {
          console.error('Stream error event:', frame.error);
          this.failAssistantMessage(assistantId, 'chat.errorProcessing');
          failed = true;
          return;
        }

        if (frame.sent_content !== undefined) {
          const sentContent = frame.sent_content;
          this.messages.update((msgs) =>
            msgs.map((m) => (m.id === userMessage.id ? { ...m, sentContent } : m))
          );
          if (!userMessage.piiChoice) this.piiFiltered.set(true);
          return;
        }

        if (frame.citations) {
          this.updateAssistantMessage(assistantId, { citations: frame.citations });
          this.followAnswer();
          return;
        }

        // Owner/admin-only: full retrieved chunks for debugging retrieval.
        if (frame.debug_chunks) {
          this.updateAssistantMessage(assistantId, { debugChunks: frame.debug_chunks });
          return;
        }

        const choice = frame.choices?.[0];
        // Any delta chunk, including the empty content deltas emitted
        // while the model reasons means generation has begun. Flip out
        // of the "searching" phase into the "thinking" phase.
        if (choice?.delta) {
          this.streamStarted.set(true);
        }
        if (choice?.delta?.content) {
          this.appendToAssistantMessage(assistantId, choice.delta.content);
          this.followAnswer();
        }
        if (isFinishFrame(frame)) {
          finished = true;
        }
      });

      if (failed) return;
      // A 200 whose body stopped before the model finished (upstream cut,
      // proxy timeout) is a failure, not a complete answer.
      if (!finished && !end.doneMarker) {
        console.error('Chat stream ended before the answer was complete', { chatbotId: this.chatbotId() });
        this.failAssistantMessage(assistantId, 'chat.errorInterrupted');
        return;
      }
      this.isLoading.set(false);
    } catch (error) {
      if (request.signal.aborted) {
        // Stop pressed (or the page left) after the last token only drops
        // the trailing citations; the answer itself is complete.
        if (finished) {
          this.isLoading.set(false);
        } else {
          this.failAssistantMessage(assistantId, 'chat.answerStopped');
        }
        return;
      }
      console.error('Error streaming chat response:', error);
      this.failAssistantMessage(assistantId, 'chat.errorProcessing');
    } finally {
      if (this.activeRequest === request) this.activeRequest = null;
    }
  }

  // Ends the exchange with a notice under the answer. A partial answer is
  // kept: replacing it would discard text the user has already read.
  private failAssistantMessage(assistantId: string, noticeKey: string): void {
    this.isLoading.set(false);
    if (this.messages().some((msg) => msg.id === assistantId)) {
      this.updateAssistantMessage(assistantId, { notice: noticeKey });
    } else {
      this.messages.update((msgs) => [
        ...msgs,
        { id: assistantId, role: 'assistant', content: '', timestamp: new Date(), notice: noticeKey },
      ]);
    }
    this.scrollToBottom();
  }

  private updateAssistantMessage(
    assistantId: string,
    changes: Pick<ChatMessage, 'citations'> | Pick<ChatMessage, 'debugChunks'> | Pick<ChatMessage, 'notice'>
  ): void {
    this.messages.update((msgs) =>
      msgs.map((msg) => (msg.id === assistantId ? { ...msg, ...changes } : msg))
    );
  }

  private appendToAssistantMessage(assistantId: string, contentChunk: string): void {
    if (this.messages().some((msg) => msg.id === assistantId)) {
      this.messages.update((msgs) =>
        msgs.map((msg) =>
          msg.id === assistantId ? { ...msg, content: msg.content + contentChunk } : msg
        )
      );
    } else {
      this.messages.update((msgs) => [
        ...msgs,
        { id: assistantId, role: 'assistant', content: contentChunk, timestamp: new Date() },
      ]);
    }
  }

  dismissPiiWarning(): void {
    this.piiWarningDismissed.set(true);
  }

  handleKeyPress(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      this.sendMessage();
    }
  }
}
