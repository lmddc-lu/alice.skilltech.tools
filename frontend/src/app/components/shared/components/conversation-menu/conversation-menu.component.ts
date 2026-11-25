import {
  ChangeDetectionStrategy,
  Component,
  Injector,
  TemplateRef,
  computed,
  contentChild,
  inject,
  input,
  output,
  viewChild,
} from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { MENU_COMPONENT, Menu, MenuContent, MenuItem, MenuTrigger } from '@angular/aria/menu';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { ChatMessage } from '../../../../interfaces/chat-i';
import {
  conversationToMarkdown,
  downloadTextFile,
  exportFileName,
  printConversation,
} from '../../../../core/conversation-export';

// The "more actions" menu of a conversation header. It exports the
// conversation as a Markdown file, or prints the rendered conversation, where
// the user saves it as PDF. Other actions on the conversation (clear it, close
// the room) come as an <ng-template #extraItems> of ngMenuItem elements, shown
// after the export ones; their values come out of itemSelected.
@Component({
  selector: 'app-conversation-menu',
  imports: [TranslatePipe, NgTemplateOutlet, Menu, MenuContent, MenuItem, MenuTrigger],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button
      type="button"
      class="conversation-menu-trigger"
      ngMenuTrigger
      [menu]="menu"
      [attr.aria-label]="'chat.moreActions' | translate"
      [title]="'chat.moreActions' | translate"
    >
      <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        <circle cx="5" cy="12" r="2"/>
        <circle cx="12" cy="12" r="2"/>
        <circle cx="19" cy="12" r="2"/>
      </svg>
    </button>
    <div class="room-card-menu-list" ngMenu #menu="ngMenu" (itemSelected)="onItem($event)">
      <ng-template ngMenuContent>
        <div ngMenuItem value="markdown" class="has-icon" [disabled]="exportDisabled()">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
            <polyline points="7 10 12 15 17 10"/>
            <line x1="12" y1="15" x2="12" y2="3"/>
          </svg>
          {{ 'chat.export.markdown' | translate }}
        </div>
        <div ngMenuItem value="pdf" class="has-icon" [disabled]="exportDisabled()">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <polyline points="6 9 6 2 18 2 18 9"/>
            <path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/>
            <rect x="6" y="14" width="12" height="8"/>
          </svg>
          {{ 'chat.export.pdf' | translate }}
        </div>
        @if (extraItems(); as extra) {
        <ng-container *ngTemplateOutlet="extra; injector: extraItemsInjector()" />
        }
      </ng-template>
    </div>
  `,
  styles: `
    :host {
      position: relative;
      display: inline-flex;
      flex-shrink: 0;
    }

    // one line per item, as wide as the longest label allows on the screen
    .room-card-menu-list {
      width: max-content;
      max-width: calc(100vw - 2rem);
    }

    .conversation-menu-trigger {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      padding: 0.35rem;
      color: inherit;
      background: transparent;
      border: 1px solid currentColor;
      border-color: color-mix(in srgb, currentColor 30%, transparent);
      border-radius: 8px;
      cursor: pointer;
      transition: background-color 0.15s ease;

      &:hover,
      &[aria-expanded='true'] {
        background-color: color-mix(in srgb, currentColor 10%, transparent);
      }
    }
  `,
})
export class ConversationMenuComponent {
  private translate = inject(TranslateService);
  private injector = inject(Injector);
  private menu = viewChild.required(Menu);

  // Heading of the exported document and base of the file name.
  title = input.required<string>();
  // How the chatbot's and the student's turns are labelled.
  assistantLabel = input.required<string>();
  userLabel = input.required<string>();
  messages = input.required<ChatMessage[]>();
  // The rendered message list, printed as is for the PDF.
  printSource = input.required<HTMLElement | null>();
  // Disables the two export items; extra items carry their own state.
  exportDisabled = input.required<boolean>();

  // Extra items, declared by the parent after the export ones.
  extraItems = contentChild<TemplateRef<void>>('extraItems');
  // The value of an extra item the user picked.
  itemSelected = output<string>();

  // The extra items are declared in the parent's template, so dependency
  // injection looks for their menu there. This injector hands them this one.
  extraItemsInjector = computed(() =>
    Injector.create({
      providers: [{ provide: MENU_COMPONENT, useValue: this.menu() }],
      parent: this.injector,
    })
  );

  // The menu closes itself and puts focus back on its button: a confirmation
  // an item opens returns focus to whatever had it when it opened.
  onItem(value: string): void {
    switch (value) {
      case 'markdown':
        this.exportMarkdown();
        return;
      case 'pdf':
        this.exportPdf();
        return;
      default:
        this.itemSelected.emit(value);
    }
  }

  private lang(): string {
    return this.translate.getCurrentLang() || this.translate.getFallbackLang() || 'en';
  }

  private formatDate(date: Date): string {
    return new Intl.DateTimeFormat(this.lang(), {
      dateStyle: 'medium',
      timeStyle: 'short',
    }).format(date);
  }

  exportMarkdown(): void {
    const now = new Date();
    const markdown = conversationToMarkdown(
      this.title(),
      this.messages(),
      {
        roles: {
          user: this.userLabel(),
          assistant: this.assistantLabel(),
          teacher: this.translate.instant('chat.teacher'),
        },
        sources: this.translate.instant('chat.export.sources'),
        exportedAt: this.translate.instant('chat.export.exportedAt'),
      },
      this.formatDate(now),
      this.lang()
    );
    downloadTextFile(exportFileName(this.title(), now, 'md'), markdown, 'text/markdown;charset=utf-8');
  }

  exportPdf(): void {
    const source = this.printSource();
    if (!source) {
      throw new Error('Conversation export: no rendered conversation to print');
    }
    const dateLine = `${this.translate.instant('chat.export.exportedAt')}: ${this.formatDate(new Date())}`;
    printConversation(source, this.title(), dateLine).catch((err) =>
      console.error('Failed to print conversation:', err)
    );
  }
}
