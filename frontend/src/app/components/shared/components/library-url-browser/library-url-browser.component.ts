import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { LibraryService } from '../../../../services/library/library.service';
import { LibraryUrl, LibraryUrlPage } from '../../../../interfaces/library-i';
import {
  ContentBrowserComponent,
  PreviewState,
  TreeNode,
} from '../content-browser/content-browser.component';
import { pagePathLabel } from '../../../../core/url-label';

// below this many characters a page is usually a cookie wall, a
// script-only page or a redirect stub rather than real content
const LOW_TEXT_CHARS = 500;

// The fetched pages of one library web page, each opening the markdown
// the chatbot reads from it. Failed pages are listed with their reason.
@Component({
  selector: 'app-library-url-browser',
  imports: [ContentBrowserComponent, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <app-content-browser
      [isOpen]="true"
      [title]="entry().title || entry().display_name"
      [treeNodes]="treeNodes()"
      [preview]="preview()"
      [emptyIcon]="'/icons/globe.svg'"
      [emptyText]="'urlContentBrowser.noUrls' | translate"
      (closed)="closed.emit()"
      (nodeClick)="loadPageContent($event)"
    />
  `,
})
export class LibraryUrlBrowserComponent {
  private libraryService = inject(LibraryService);
  private translate = inject(TranslateService);

  entry = input.required<LibraryUrl>();

  closed = output<void>();

  preview = signal<PreviewState>({ type: 'idle' });

  treeNodes = computed<TreeNode[]>(() =>
    this.entry().pages.map((page) => this.pageNode(page))
  );

  loadPageContent(node: TreeNode): void {
    const page = this.entry().pages.find((p) => p.id === node.data?.['pageId']);
    if (!page) return;
    const fileName = page.title || node.name;
    if (page.failure_reason !== null) {
      this.preview.set({ type: 'no-content', fileName });
      return;
    }

    this.preview.set({ type: 'loading', fileName });
    this.libraryService.getUrlPageContent(this.entry().id, page.id).subscribe({
      next: (result) => {
        this.preview.set({
          type: 'content',
          fileName,
          content: result.content,
          totalChunks: 0,
          externalUrl: page.url,
        });
      },
      error: (err) => {
        console.error('Failed to load web page content:', err);
        this.preview.set({ type: 'error', fileName });
      },
    });
  }

  private pageNode(page: LibraryUrlPage): TreeNode {
    const node: TreeNode = {
      name: pagePathLabel(this.entry().url, page.url),
      value: `url-page:${page.id}`,
      icon: '/icons/globe.svg',
      type: 'url-page',
      data: { pageId: page.id },
    };
    if (page.failure_reason !== null) {
      return {
        ...node,
        detail: this.translate.instant(`library.urlFailure.${page.failure_reason}`),
        tone: 'error',
      };
    }

    const lowText = page.char_count < LOW_TEXT_CHARS;
    const size = lowText
      ? this.translate.instant('library.urlPageChars', { count: page.char_count })
      : this.translate.instant('library.urlPageKiloChars', {
          count: Math.round(page.char_count / 1000),
        });
    const meta = [
      page.content_type?.startsWith('application/pdf') ? 'PDF' : null,
      size,
      lowText ? this.translate.instant('library.urlPageLowText') : null,
    ]
      .filter((part) => part !== null)
      .join(' · ');
    return {
      ...node,
      detail: page.title || undefined,
      meta,
      tone: lowText ? 'warning' : undefined,
    };
  }
}
