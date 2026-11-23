import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import {
  LibraryUrl,
  RejectedLibraryUrl,
  UrlLimits,
} from '../../../../interfaces/library-i';
import { LibraryService } from '../../../../services/library/library.service';
import {
  CrawlSettingsComponent,
  crawlMaxPagesValid,
} from '../crawl-settings/crawl-settings.component';

// Adds web pages to the library from a pasted list, one address per line,
// optionally as crawls of the same-site pages below each address. Lines the
// API refuses stay in the box with their reason, so they can be fixed. The
// add button belongs to the surrounding dialog's footer, which calls add().
@Component({
  selector: 'app-url-adder',
  imports: [TranslatePipe, CrawlSettingsComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './url-adder.component.html',
  styleUrl: './url-adder.component.scss',
})
export class UrlAdderComponent {
  private libraryService = inject(LibraryService);
  private translate = inject(TranslateService);

  // the user's crawl caps, from the web page list
  limits = input.required<UrlLimits>();

  added = output<LibraryUrl[]>();
  // every pasted line was accepted, so a surrounding dialog can close
  completed = output<void>();

  urlsText = signal('');
  followLinks = signal(false);
  crawlDepth = signal(1);
  maxPages = linkedSignal(() => this.limits().max_crawl_pages);
  adding = signal(false);
  rejected = signal<RejectedLibraryUrl[]>([]);
  error = signal<string | null>(null);

  pastedUrls = computed(() =>
    this.urlsText()
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0)
  );

  // lines over the per-add limit, which the user must remove first
  extraUrls = computed(() =>
    Math.max(0, this.pastedUrls().length - this.limits().urls_per_add)
  );

  canAdd = computed(
    () =>
      this.pastedUrls().length > 0 &&
      this.extraUrls() === 0 &&
      !this.adding() &&
      (!this.followLinks() || crawlMaxPagesValid(this.maxPages(), this.limits()))
  );

  add(): void {
    if (!this.canAdd()) return;

    const crawlDepth = this.followLinks() ? this.crawlDepth() : 0;
    const maxPages = this.followLinks() ? this.maxPages() : 1;

    this.adding.set(true);
    this.error.set(null);
    this.rejected.set([]);
    this.libraryService
      .addUrls(this.pastedUrls(), crawlDepth, maxPages)
      .subscribe({
        next: (response) => {
          this.rejected.set(response.rejected);
          this.urlsText.set(response.rejected.map((r) => r.url).join('\n'));
          this.adding.set(false);
          if (response.added.length > 0) {
            this.added.emit(response.added);
          }
          if (response.rejected.length === 0) {
            this.completed.emit();
          }
        },
        error: (err) => {
          console.error('Error adding web pages:', err);
          this.error.set(
            typeof err.error?.detail === 'string'
              ? err.error.detail
              : this.translate.instant('library.urlAddError')
          );
          this.adding.set(false);
        },
      });
  }
}
