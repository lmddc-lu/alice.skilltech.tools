import {
  Component,
  ChangeDetectionStrategy,
  signal,
  input,
  output,
  inject,
  effect,
} from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import {
  ChatbotService,
  ChatbotUrlPage,
  ChatbotUrlSource,
} from '../../../../services/chatbot/chatbot.service';
import {
  ContentBrowserComponent,
  TreeNode,
  PreviewState,
} from '../content-browser/content-browser.component';
import { pagePathLabel } from '../../../../core/url-label';

@Component({
  selector: 'app-url-content-browser',
  imports: [ContentBrowserComponent, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './url-content-browser.component.html',
})
export class UrlContentBrowserComponent {
  private chatbotService = inject(ChatbotService);

  chatbotId = input.required<string>();
  isOpen = input<boolean>(false);
  urls = input<ChatbotUrlSource[]>([]);

  closed = output<void>();

  treeNodes = signal<TreeNode[]>([]);
  preview = signal<PreviewState>({ type: 'idle' });

  constructor() {
    effect(() => {
      if (this.isOpen()) {
        this.initTree();
      }
    });
  }

  // A single page is one leaf named by its title; a crawl is a folder of
  // the pages it reached, each named by its path with its title below, since
  // pages of one site often share a title. Pages that could not be fetched
  // have no indexed text and are left out.
  initTree(): void {
    this.treeNodes.set(
      this.urls().map((entry) => {
        const pages = entry.pages
          .filter((page) => page.failure_reason === null)
          .map((page) => this.pageNode(entry, page));
        if (entry.crawl_depth === 0 && pages.length === 1) {
          return {
            ...pages[0],
            name: entry.title || entry.display_name,
            detail: undefined,
            meta: new URL(entry.url).hostname,
          };
        }
        return {
          name: entry.title || entry.display_name,
          value: `url:${entry.id}`,
          icon: '/icons/globe.svg',
          type: 'url-crawl',
          meta: new URL(entry.url).hostname,
          children: pages,
          expanded: false,
        };
      }),
    );
    this.preview.set({ type: 'idle' });
  }

  onNodeClick(node: TreeNode): void {
    if (node.type === 'url-page') {
      this.loadPageContent(node);
    }
  }

  private pageNode(entry: ChatbotUrlSource, page: ChatbotUrlPage): TreeNode {
    const name = pagePathLabel(entry.url, page.url);
    return {
      name,
      value: `url-page:${page.id}`,
      icon: '/icons/globe.svg',
      type: 'url-page',
      detail: page.title || undefined,
      data: {
        urlId: entry.id,
        pageId: page.id,
        externalUrl: page.url,
        previewTitle: page.title || name,
      },
    };
  }

  private loadPageContent(node: TreeNode): void {
    const urlId = node.data?.['urlId'] as string;
    const pageId = node.data?.['pageId'] as string;
    const externalUrl = node.data?.['externalUrl'] as string;
    const fileName = node.data?.['previewTitle'] as string;
    this.preview.set({ type: 'loading', fileName });

    this.chatbotService
      .getUrlPageParsedContent(this.chatbotId(), urlId, pageId)
      .subscribe({
        next: (result) => {
          this.preview.set({
            type: 'content',
            fileName,
            content: result.content,
            totalChunks: result.total_chunks,
            externalUrl,
          });
        },
        error: (err) => {
          if (err.status === 404) {
            this.preview.set({ type: 'no-content', fileName });
          } else {
            this.preview.set({ type: 'error', fileName });
          }
        },
      });
  }
}
