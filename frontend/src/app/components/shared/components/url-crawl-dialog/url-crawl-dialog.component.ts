import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
} from '@angular/core';
import { _IdGenerator } from '@angular/cdk/a11y';
import { TranslatePipe } from '@ngx-translate/core';
import { ModalDialogDirective } from '../../../../core/modal-dialog.directive';
import { LibraryUrl, UrlLimits } from '../../../../interfaces/library-i';
import {
  CrawlSettingsComponent,
  crawlMaxPagesValid,
} from '../crawl-settings/crawl-settings.component';

export interface UrlCrawlSaveEvent {
  crawlDepth: number;
  maxPages: number;
}

// Edits the crawl depth and page cap of a library web page. The parent saves
// on `save`, which fetches the page again and syncs the chatbots using it,
// and passes the saving state and any error back in.
@Component({
  selector: 'app-url-crawl-dialog',
  imports: [TranslatePipe, ModalDialogDirective, CrawlSettingsComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './url-crawl-dialog.component.html',
  styleUrl: './url-crawl-dialog.component.scss',
})
export class UrlCrawlDialogComponent {
  entry = input.required<LibraryUrl>();
  limits = input.required<UrlLimits>();
  isSaving = input.required<boolean>();
  errorMessage = input.required<string | null>();

  closed = output<void>();
  save = output<UrlCrawlSaveEvent>();

  readonly titleId = inject(_IdGenerator).getId('url-crawl-dialog-title-');

  // a single page starts the crawl controls at depth 1 and the page cap
  followLinks = linkedSignal(() => this.entry().crawl_depth > 0);
  crawlDepth = linkedSignal(() => Math.max(this.entry().crawl_depth, 1));
  maxPages = linkedSignal(() =>
    this.entry().crawl_depth > 0
      ? this.entry().max_pages
      : this.limits().max_crawl_pages
  );

  private settings = computed<UrlCrawlSaveEvent>(() =>
    this.followLinks()
      ? { crawlDepth: this.crawlDepth(), maxPages: this.maxPages() }
      : { crawlDepth: 0, maxPages: 1 }
  );

  canSave = computed(() => {
    const settings = this.settings();
    const entry = this.entry();
    const changed =
      settings.crawlDepth !== entry.crawl_depth ||
      settings.maxPages !== entry.max_pages;
    return (
      changed &&
      !this.isSaving() &&
      (!this.followLinks() || crawlMaxPagesValid(this.maxPages(), this.limits()))
    );
  });

  cancel(): void {
    if (this.isSaving()) return;
    this.closed.emit();
  }

  submit(): void {
    if (!this.canSave()) return;
    this.save.emit(this.settings());
  }
}
