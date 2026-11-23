import {
  ChangeDetectionStrategy,
  Component,
  computed,
  input,
} from '@angular/core';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';
import { TranslatePipe } from '@ngx-translate/core';
import { LibraryUrl } from '../../../../interfaces/library-i';
import { PluralKeyPipe } from '../../../../core/plural-key.pipe';
import { RelativeTimePipe } from '../../../../core/relative-time.pipe';
import { nowSignal } from '../../../../core/clock';

// Fetch state of a library web page in two short lines: the address
// (projected), whether it is ready and how many pages; then unusable pages,
// when it was refreshed and changed (relative, exact date in the tooltip),
// and the pages link (projected with the fetchAction attribute). A failure
// comes with what to do about it.
@Component({
  selector: 'app-url-fetch-status',
  imports: [TranslatePipe, LocalizedDatePipe, PluralKeyPipe, RelativeTimePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './url-fetch-status.component.html',
  styleUrl: './url-fetch-status.component.scss',
})
export class UrlFetchStatusComponent {
  entry = input.required<LibraryUrl>();

  usablePages = computed(() =>
    this.entry().pages.filter((page) => page.failure_reason === null)
  );

  failedPages = computed(() =>
    this.entry().pages.filter((page) => page.failure_reason !== null)
  );

  totalChars = computed(() =>
    this.usablePages().reduce((sum, page) => sum + page.char_count, 0)
  );

  // thousands of characters, the unit the teacher compares pages by
  kiloChars = computed(() => Math.max(1, Math.round(this.totalChars() / 1000)));

  // moves the "x min ago" labels on while the page stays open
  readonly now = nowSignal(60_000);

  // "changed" only when it differs from the refresh (same fetch otherwise)
  showChanged = computed(() => {
    const { last_fetched_at, last_changed_at } = this.entry();
    if (!last_changed_at || !last_fetched_at) return !!last_changed_at;
    return (
      Math.abs(
        new Date(last_changed_at).getTime() - new Date(last_fetched_at).getTime()
      ) > 60_000
    );
  });
}
