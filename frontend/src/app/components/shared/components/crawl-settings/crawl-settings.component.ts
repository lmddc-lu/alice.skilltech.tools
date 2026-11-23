import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  model,
} from '@angular/core';
import { _IdGenerator } from '@angular/cdk/a11y';
import { TranslatePipe } from '@ngx-translate/core';
import { UrlLimits } from '../../../../interfaces/library-i';

// Whether a crawl page cap is a whole number within the user's limit.
export function crawlMaxPagesValid(maxPages: number, limits: UrlLimits): boolean {
  return (
    Number.isInteger(maxPages) && maxPages >= 1 && maxPages <= limits.max_crawl_pages
  );
}

// Crawl controls of a library web page, shared by the add and edit dialogs:
// whether to also fetch the same-site subpages, how many link hops deep and
// how many pages at most, within the user's limits.
@Component({
  selector: 'app-crawl-settings',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './crawl-settings.component.html',
  styleUrl: './crawl-settings.component.scss',
})
export class CrawlSettingsComponent {
  limits = input.required<UrlLimits>();
  followLinks = model.required<boolean>();
  crawlDepth = model.required<number>();
  maxPages = model.required<number>();

  depthOptions = computed(() =>
    Array.from({ length: this.limits().max_crawl_depth }, (_, index) => index + 1)
  );

  maxPagesValid = computed(() => crawlMaxPagesValid(this.maxPages(), this.limits()));
  // ties the max pages field to the message saying why its value is refused
  readonly maxPagesErrorId = inject(_IdGenerator).getId('crawl-max-pages-error-');
}
