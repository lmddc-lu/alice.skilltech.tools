import {
  Component,
  ChangeDetectionStrategy,
  ChangeDetectorRef,
  DestroyRef,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { LocalizedDatePipe } from '../../../core/localized-date.pipe';
import { TranslatePipe } from '@ngx-translate/core';
import { MarkdownComponent } from 'ngx-markdown';
import { MlangPipe } from '../../../core/mlang.pipe';
import {
  FilePreview,
  FilePreviewModalComponent,
} from '../components/file-preview-modal/file-preview-modal.component';
import { RetryCountdownComponent } from '../components/retry-countdown/retry-countdown.component';
import {
  citationIds,
  formatCitations,
  groupCitations,
  isWebPageCitation,
  writtenCitationIds,
} from '../../../core/citations';
import {
  ChatMessage,
  Citation,
  CitationTooltip,
  GroupedCitation,
} from '../../../interfaces/chat-i';
import { TextPart, splitOnDetected, splitOnPlaceholders } from '../../../core/pii-confirmation';

export type StreamIndicator = 'none' | 'searching' | 'thinking';

// Renders a conversation: markdown answers with citations, the hover card
// behind a citation marker, click-to-zoom on diagrams, the copy button and
// the retrieved-chunks debug panel. The host element is layout-transparent
// so the global `.chat-messages .messages-list` styles apply unchanged.
@Component({
  selector: 'app-chat-message-list',
  imports: [
    CommonModule,
    LocalizedDatePipe,
    TranslatePipe,
    MarkdownComponent,
    MlangPipe,
    FilePreviewModalComponent,
    RetryCountdownComponent,
  ],
  styles: `
    :host {
      display: contents;
    }

    // A user message with personal data: plain text with the detected words
    // highlighted. Held back (grayed bubble, see .pii-pending in styles.scss)
    // until the user picks mask, keep or edit in the prompt under it; then
    // the text the AI received, when the filter changed it.
    .pii-message {
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }

    .pii-message-body {
      margin: 0;
    }

    // highlighted while the user decides; once sent, the bubble shows what
    // the AI received and only the placeholders keep a mark
    .pii-word-pending {
      border-radius: 3px;
      padding: 0 2px;
      color: var(--gray-800);
      background: rgba(255, 188, 21, 0.35);
    }

    .pii-word-masked {
      text-decoration: underline dotted rgba(255, 255, 255, 0.7);
      text-underline-offset: 3px;
    }

    // The prompt sits under the bubble, right-aligned like it. Divs, not
    // paragraphs: the chat's global p rule paints paragraphs white.
    .pii-prompt {
      max-width: 80%;
      display: flex;
      flex-direction: column;
      align-items: flex-end;
      gap: 0.5rem;
      text-align: right;
    }

    .pii-prompt-title {
      display: flex;
      align-items: center;
      gap: 0.375rem;
      font-weight: 600;
      font-size: 0.85rem;
      color: var(--gray-700);
    }

    .pii-prompt-hint {
      font-size: 0.8rem;
      line-height: 1.5;
      color: var(--gray-600);
    }

    .pii-prompt-actions {
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: 0.5rem;
    }

    .pii-prompt-actions .btn {
      padding: 0.35rem 0.75rem;
      font-size: 0.8rem;
    }
  `,
  template: `
    <!-- Citation markers are rendered inside the markdown output, so their
         hover and keyboard focus are delegated from the <markdown> element
         below via mouseover/mouseout and focusin/focusout (the bubbling
         equivalents of focus/blur). The lint rule only recognises focus/blur
         and flags every ancestor of the element, hence the block disable. -->
    <!-- eslint-disable @angular-eslint/template/mouse-events-have-key-events -->
    <div class="messages-list">
      @for (message of messages(); track message.id) {
      <div class="message" [class]="'message-' + message.role">
        @if (message.role === 'assistant') {
        <div class="message-avatar" [class.has-custom-avatar]="hasCustomAvatar()">
          <img [src]="avatarUrl()" [alt]="'chat.aiAvatarAlt' | translate" width="24" height="24" />
        </div>
        }
        <div class="message-content">
          @if (message.role === 'teacher') {
          <span class="message-author">{{ 'chat.teacher' | translate }}</span>
          }
          @if (message.role === 'user' && (message.piiDetected?.length || message.sentContent)) {
          <div class="message-text pii-message" [class.pii-pending]="isHeld(message)">
            <p class="pii-message-body">@for (part of piiParts(message); track $index) {@if (part.detected) {<span
                  [class.pii-word-pending]="isHeld(message)"
                  [class.pii-word-masked]="!isHeld(message)"
                  [attr.title]="isHeld(message) ? null : (piiConfirmKeys() + '.maskedWord' | translate)"
                >{{ part.text }}</span>} @else {{{ part.text }}}}</p>
          </div>
          @if (isHeld(message)) {
          <div class="pii-prompt" role="group" [attr.aria-label]="piiConfirmKeys() + '.title' | translate">
            <div class="pii-prompt-title">
              <img src="/icons/lock.svg" alt="" width="14" height="14" />
              {{ piiConfirmKeys() + '.title' | translate }}
            </div>
            <div class="pii-prompt-hint">
              {{ piiConfirmKeys() + '.message' | translate }}
            </div>
            <div class="pii-prompt-actions">
              <button
                type="button"
                class="btn btn-ghost"
                (click)="piiEdit.emit(message.id)"
                (keydown.escape)="piiEdit.emit(message.id)"
              >
                {{ piiConfirmKeys() + '.edit' | translate }}
              </button>
              <button type="button" class="btn btn-secondary" (click)="piiKeep.emit(message.id)">
                {{ piiConfirmKeys() + '.keep' | translate }}
              </button>
              <button type="button" class="btn btn-primary" (click)="piiMask.emit(message.id)">
                {{ piiConfirmKeys() + '.mask' | translate }}
              </button>
            </div>
          </div>
          }
          } @else {
          <markdown
            class="variable-binding message-text"
            katex
            [mermaid]="renderMermaidFor(message)"
            [data]="formatCitations(message)"
            (click)="onMessageTextClick($event)"
            (mouseover)="onCitationHover($event, message)"
            (mouseout)="onCitationLeave($event)"
            (focusin)="onCitationHover($event, message)"
            (focusout)="onCitationLeave($event)"
          ></markdown>
          }
          <!-- eslint-enable @angular-eslint/template/mouse-events-have-key-events -->
          @if (message.notice) {
          <div class="message-notice" role="alert">{{ message.notice | translate }}</div>
          }
          @if (message.id === retryMessageId()) {
          <app-retry-countdown (retry)="retry.emit(message.id)" />
          }
          @if (message.citations?.length) {
          <div class="citations-list">
            @for (group of groupCitations(message.citations!, message.content); track group.file_name) {
            <a
              class="citation-item"
              [href]="getCitationUrl(group)"
              [attr.target]="citationTarget()"
              rel="noopener"
              [title]="group.file_name | mlang"
              (click)="onSourceClick($event, group)"
            >
              @for (id of group.ids; track id) {
              <span class="citation-number">{{ id }}</span>
              }
              @if (isWebPageCitation(group)) {
              <img
                class="citation-source-icon"
                src="/icons/globe.svg"
                width="14"
                height="14"
                [alt]="'chat.webPageSource' | translate"
                [title]="'chat.webPageSource' | translate"
              />
              }
              <span class="citation-filename">{{ group.file_name | mlang }}</span>
            </a>
            }
          </div>
          }
          @if (message.debugChunks?.length) {
          <div class="debug-chunks" [class.open]="isDebugChunksOpen(message.id)">
            <button
              type="button"
              class="debug-chunks-toggle"
              (click)="toggleDebugChunks(message.id)"
              [title]="'chat.retrievedChunks' | translate"
              [attr.aria-label]="'chat.retrievedChunks' | translate"
              [attr.aria-expanded]="isDebugChunksOpen(message.id)"
            >
              <span class="debug-chunks-caret">{{
                isDebugChunksOpen(message.id) ? '▾' : '▸'
              }}</span>
              {{ message.debugChunks!.length }}
            </button>
            @if (isDebugChunksOpen(message.id)) {
            <div class="debug-chunks-list">
              @for (chunk of message.debugChunks!; track chunk.id) {
              <div class="debug-chunk">
                <div class="debug-chunk-header">
                  <span class="debug-chunk-id">#{{ chunk.id }}</span>
                  <span class="debug-chunk-file">{{ chunk.file_name | mlang }}</span>
                  @if (chunk.chunk_index !== null && chunk.chunk_index !== undefined) {
                  <span class="debug-chunk-pos"
                    >chunk {{ chunk.chunk_index
                    }}@if (chunk.total_chunks !== null && chunk.total_chunks !== undefined) {/{{ chunk.total_chunks }}}</span
                  >
                  }
                  @if (chunk.score !== null) {
                  <span class="debug-chunk-score"
                    >score {{ chunk.score | number : '1.3-3' }}</span
                  >
                  }
                </div>
                @if (chunk.headings?.length) {
                <div class="debug-chunk-headings">
                  {{ chunk.headings!.join(' › ') }}
                </div>
                }
                <pre class="debug-chunk-content">{{ chunk.content }}</pre>
              </div>
              }
            </div>
            }
          </div>
          }
          <div class="message-footer">
            <span class="message-timestamp">
              {{ message.timestamp | localizedDate : timestampFormat() }}
            </span>
            @if (message.role === 'assistant' && message.content && !isMessageStreaming(message)) {
            <button
              type="button"
              class="message-copy-btn"
              [class.copied]="copiedMessageId() === message.id"
              (click)="copyMessage(message)"
              [title]="copyLabel(message.id) | translate"
              [attr.aria-label]="copyLabel(message.id) | translate"
            >
              <img
                [src]="
                  copiedMessageId() === message.id
                    ? '/icons/check.svg'
                    : '/icons/copy.svg'
                "
                alt=""
                width="14"
                height="14"
              />
            </button>
            }
          </div>
        </div>
        @if (message.role === 'user') {
        <div class="message-avatar user">
          <img src="/icons/user_yellow.png" alt="User" />
        </div>
        }
      </div>
      } @if (indicator() !== 'none') {
      <div class="message message-assistant">
        <div class="message-avatar" [class.has-custom-avatar]="hasCustomAvatar()">
          <img [src]="avatarUrl()" alt="Assistant" />
        </div>
        <div class="message-content">
          @if (indicator() === 'searching') {
          <div class="message-thinking" role="status" [attr.aria-label]="'chat.searching' | translate">
            <img src="/icons/search.svg" alt="" class="thinking-icon" width="16" height="16" />
            <span class="thinking-label">{{ 'chat.searching' | translate }}</span>
          </div>
          } @else {
          <div class="message-thinking" role="status" [attr.aria-label]="'chat.thinking' | translate">
            <img src="/icons/stars_yellow.svg" alt="" class="thinking-icon" width="16" height="16" />
            <span class="thinking-label">{{ 'chat.thinking' | translate }}</span>
          </div>
          }
        </div>
      </div>
      }
    </div>

    @if (diagramZoomed()) {
    <div
      class="diagram-zoom"
      role="dialog"
      aria-modal="true"
      [attr.aria-label]="'chat.enlargedDiagram' | translate"
      (click)="closeDiagramZoom()"
      (document:keydown.escape)="closeDiagramZoom()"
    >
      <button
        type="button"
        class="diagram-zoom-close"
        [attr.aria-label]="'chat.dismiss' | translate"
      >
        ✕
      </button>
      <div class="diagram-zoom-content" #diagramZoomContent></div>
    </div>
    }

    @if (previewedFile(); as preview) {
    <app-file-preview-modal
      [fileName]="preview.fileName"
      [url]="preview.url"
      (closed)="previewedFile.set(null)"
    />
    }

    @if (citationTooltip(); as tip) {
    <div
      class="citation-tooltip"
      role="tooltip"
      [class.below]="tip.placement === 'below'"
      [style.top.px]="tip.top"
      [style.left.px]="tip.left"
      (mouseenter)="cancelCitationTooltipHide()"
      (mouseleave)="hideCitationTooltip()"
    >
      <div class="citation-tooltip-header">
        <span class="citation-tooltip-id">{{ tip.displayId }}</span>
        @if (tip.isWebPage) {
        <img
          class="citation-tooltip-source-icon"
          src="/icons/globe.svg"
          width="14"
          height="14"
          [alt]="'chat.webPageSource' | translate"
        />
        }
        <span class="citation-tooltip-file">{{ tip.fileName | mlang }}</span>
        <a
          class="citation-tooltip-open"
          [href]="tip.href"
          [attr.target]="citationTarget()"
          rel="noopener"
          (click)="onSourceClick($event, tip.source)"
          [title]="'chat.openSource' | translate"
          [attr.aria-label]="'chat.openSource' | translate"
        >
          <img src="/icons/external-link.svg" width="14" height="14" alt="" />
        </a>
      </div>
      @if (tip.headings.length) {
      <div class="citation-tooltip-headings">{{ tip.headings.join(' › ') }}</div>
      }
      <!-- Rendered as markdown: soft line breaks from PDF extraction join into
           paragraphs, and web page chunks keep their lists and links. -->
      <markdown class="citation-tooltip-text" [data]="tip.content"></markdown>
    </div>
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChatMessageListComponent {
  private cdr = inject(ChangeDetectorRef);
  private destroyRef = inject(DestroyRef);

  // How long the copy button keeps its checkmark after a successful copy.
  private static readonly COPIED_FEEDBACK_MS = 2000;
  private static readonly CITATION_TOOLTIP_MAX_WIDTH = 400;
  private static readonly CITATION_TOOLTIP_MARGIN = 8;

  messages = input.required<ChatMessage[]>();
  // Id of the assistant message still being generated, or null. Mermaid must
  // not run on a partial diagram (it throws) and the copy button waits for the
  // final text, so both are gated on it.
  streamingMessageId = input<string | null>(null);
  // Effective avatar of the assistant (custom upload or persona default).
  avatarUrl = input.required<string>();
  // Custom uploads are square photos (cover-cropped); persona PNGs are tall
  // portraits that need oversize-and-offset framing.
  hasCustomAvatar = input<boolean>(false);
  // Where citation links open. '_parent' breaks out of an iframe to the host
  // page; '_blank' opens a new tab.
  citationTarget = input<string>('_blank');
  // Builds the preview link of a cited file; the caller knows which endpoint
  // (chatbot preview with password, or room preview under the room cookie).
  previewUrl = input.required<(fileId: string | null) => string>();
  // Progress row shown after the last message while an answer is on its way.
  indicator = input<StreamIndicator>('none');
  // Translation keys of the PII prompt. The room has its own: it speaks to
  // students with "tu" and says the teacher is told.
  piiConfirmKeys = input<string>('chat.piiConfirm');
  // Id of the failed answer that offers a retry button, or null for none.
  retryMessageId = input<string | null>(null);

  // The user's answer, inside the bubble, to a message the PII filter held
  // back: the id of the message to mask and send, send as is, or edit.
  piiMask = output<string>();
  piiKeep = output<string>();
  piiEdit = output<string>();
  // The user asks again for the failed answer with this id.
  retry = output<string>();

  private host = inject<ElementRef<HTMLElement>>(ElementRef);

  constructor() {
    const hoverQuery = window.matchMedia('(hover: none)');
    const onHoverChange = (e: MediaQueryListEvent) => this.hoverless.set(e.matches);
    hoverQuery.addEventListener('change', onHoverChange);
    this.destroyRef.onDestroy(() =>
      hoverQuery.removeEventListener('change', onHoverChange)
    );

    // Lazy-load mermaid the first time a finalized message contains a diagram.
    effect(() => {
      if (this.mermaidLoaded()) return;
      const needsMermaid = this.messages().some(
        (m) => !this.isMessageStreaming(m) && m.content.includes('```mermaid')
      );
      if (needsMermaid) this.ensureMermaid();
    });
  }

  // Badges only the ids the API returned a citation for. A streaming message
  // has none yet, so every id it writes in a marker is badged until they come.
  formatCitations(message: ChatMessage): string {
    const knownIds = this.isMessageStreaming(message)
      ? writtenCitationIds(message.content)
      : citationIds(message.citations ?? []);
    return formatCitations(message.content, knownIds);
  }

  // A message the PII filter held back, waiting for the user's choice.
  isHeld(message: ChatMessage): boolean {
    return !!message.piiDetected?.length && !message.piiChoice;
  }

  // Held: the user's words with the detections highlighted. Sent: the text
  // the AI received, with its placeholders marked.
  piiParts(message: ChatMessage): TextPart[] {
    if (this.isHeld(message)) return splitOnDetected(message.content, message.piiDetected ?? []);
    return splitOnPlaceholders(message.sentContent ?? message.content);
  }

  // Moves keyboard focus to the mask action of a held-back message, so the
  // user can answer without reaching for the mouse.
  focusPiiPrompt(): void {
    this.host.nativeElement.querySelector<HTMLButtonElement>('.pii-prompt-actions .btn-primary')?.focus();
  }

  groupCitations(citations: Citation[], content: string): GroupedCitation[] {
    return groupCitations(citations, content);
  }

  isWebPageCitation(group: GroupedCitation): boolean {
    return isWebPageCitation(group);
  }

  getCitationUrl(source: Pick<Citation, 'file_id' | 'source_url'>): string {
    if (source.source_url) return source.source_url;
    return this.previewUrl()(source.file_id);
  }

  // Cited stored file shown in the preview modal, null when closed.
  previewedFile = signal<FilePreview | null>(null);

  // Opens a cited stored file in the preview modal instead of following the
  // link. Web pages, and clicks asking for a new tab or window, keep the link.
  onSourceClick(
    event: MouseEvent,
    source: Pick<Citation, 'file_name' | 'file_id' | 'source_url'>
  ): void {
    if (source.source_url || !source.file_id) return;
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    this.hideCitationTooltip();
    this.previewedFile.set({
      fileName: source.file_name,
      url: this.previewUrl()(source.file_id),
    });
  }

  // Mermaid ships a 3.6MB bundle, so it is dynamically imported and attached to
  // the global scope only once a finalized message actually contains a diagram
  // (ngx-markdown's renderMermaid reads a global `mermaid`).
  mermaidLoaded = signal<boolean>(false);
  private mermaidLoading = false;

  private async ensureMermaid(): Promise<void> {
    if (this.mermaidLoaded() || this.mermaidLoading) return;
    this.mermaidLoading = true;
    const mermaid = (await import('mermaid')).default;
    (globalThis as { mermaid?: unknown }).mermaid = mermaid;
    this.mermaidLoaded.set(true);
  }

  isMessageStreaming(message: ChatMessage): boolean {
    return message.id === this.streamingMessageId();
  }

  renderMermaidFor(message: ChatMessage): boolean {
    return this.mermaidLoaded() && !this.isMessageStreaming(message);
  }

  // Click-to-zoom on a rendered diagram. A clone of the SVG is shown in a
  // full-screen overlay, so the diagram stays in the message and the chat
  // layout never reflows. Clicking the overlay (or Escape) restores the
  // normal size.
  diagramZoomed = signal<boolean>(false);
  private diagramZoomContent = viewChild<ElementRef<HTMLElement>>('diagramZoomContent');

  onMessageTextClick(event: MouseEvent): void {
    const diagram = (event.target as Element).closest('.mermaid');
    const svg = diagram?.querySelector('svg');
    if (!svg) return;
    this.diagramZoomed.set(true);
    // The overlay host only exists once the @if block is rendered.
    this.cdr.detectChanges();
    const host = this.diagramZoomContent()?.nativeElement;
    if (!host) {
      throw new Error('Diagram zoom overlay was not rendered');
    }
    host.replaceChildren(svg.cloneNode(true));
  }

  closeDiagramZoom(): void {
    this.diagramZoomed.set(false);
  }

  citationTooltip = signal<CitationTooltip | null>(null);
  // Hiding is delayed so the pointer can travel from the marker into the card.
  private citationTooltipHideTimer: ReturnType<typeof setTimeout> | null = null;

  onCitationHover(event: Event, message: ChatMessage): void {
    const marker = (event.target as Element).closest<HTMLElement>('.inline-citation');
    if (!marker) return;
    const originalId = Number(marker.dataset['citationId']);
    const citation = message.citations?.find((c) => c.id === originalId);
    if (!citation?.content) return;

    this.cancelCitationTooltipHide();
    const rect = marker.getBoundingClientRect();
    const half =
      Math.min(
        ChatMessageListComponent.CITATION_TOOLTIP_MAX_WIDTH,
        window.innerWidth - 2 * ChatMessageListComponent.CITATION_TOOLTIP_MARGIN
      ) / 2;
    const centerX = rect.left + rect.width / 2;
    const minX = ChatMessageListComponent.CITATION_TOOLTIP_MARGIN + half;
    const maxX =
      window.innerWidth - ChatMessageListComponent.CITATION_TOOLTIP_MARGIN - half;
    // Open towards the larger half of the viewport so the card always fits.
    const placement = rect.top >= window.innerHeight / 2 ? 'above' : 'below';
    this.citationTooltip.set({
      displayId: Number(marker.textContent),
      fileName: citation.file_name,
      headings: citation.headings ?? [],
      content: citation.content,
      href: this.getCitationUrl(citation),
      isWebPage: isWebPageCitation(citation),
      source: citation,
      top: placement === 'above' ? rect.top : rect.bottom,
      left: Math.min(Math.max(centerX, minX), maxX),
      placement,
    });
  }

  onCitationLeave(event: Event): void {
    if (!(event.target as Element).closest('.inline-citation')) return;
    this.cancelCitationTooltipHide();
    this.citationTooltipHideTimer = setTimeout(() => this.hideCitationTooltip(), 150);
  }

  cancelCitationTooltipHide(): void {
    if (this.citationTooltipHideTimer === null) return;
    clearTimeout(this.citationTooltipHideTimer);
    this.citationTooltipHideTimer = null;
  }

  hideCitationTooltip(): void {
    this.cancelCitationTooltipHide();
    if (this.citationTooltip() === null) return;
    this.citationTooltip.set(null);
    // Scroll and timer callbacks run outside Angular's template event path.
    this.cdr.markForCheck();
  }

  // Message ids whose retrieved-chunks debug panel is expanded.
  private expandedDebug = signal<Set<string>>(new Set());

  isDebugChunksOpen(messageId: string): boolean {
    return this.expandedDebug().has(messageId);
  }

  toggleDebugChunks(messageId: string): void {
    this.expandedDebug.update((open) => {
      const next = new Set(open);
      if (next.has(messageId)) {
        next.delete(messageId);
      } else {
        next.add(messageId);
      }
      return next;
    });
  }

  // Touch devices never hover, so the message footer is permanently visible
  // there. The full date would then eat a third of a phone-width row, so those
  // devices show the time alone.
  private hoverless = signal(window.matchMedia('(hover: none)').matches);

  timestampFormat = computed(() => (this.hoverless() ? 'shortTime' : 'short'));

  // Id of the message whose copy button currently shows the "copied" state.
  copiedMessageId = signal<string | null>(null);
  private copiedResetTimeout: ReturnType<typeof setTimeout> | null = null;

  copyLabel(messageId: string): string {
    return this.copiedMessageId() === messageId
      ? 'chat.copied'
      : 'chat.copyResponse';
  }

  // Copies the raw markdown, so lists, tables and code blocks survive the paste.
  async copyMessage(message: ChatMessage): Promise<void> {
    try {
      await navigator.clipboard.writeText(message.content);
      this.copiedMessageId.set(message.id);
      if (this.copiedResetTimeout) clearTimeout(this.copiedResetTimeout);
      this.copiedResetTimeout = setTimeout(
        () => this.copiedMessageId.set(null),
        ChatMessageListComponent.COPIED_FEEDBACK_MS
      );
    } catch (err) {
      console.error('Failed to copy message:', err);
    }
  }
}
