import {
  ChangeDetectorRef,
  OnDestroy,
  Pipe,
  PipeTransform,
  inject,
} from '@angular/core';
import { TranslateService } from '@ngx-translate/core';
import { Subscription } from 'rxjs';

type DateInput = Date | string | number | null | undefined;

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
// Past the day before yesterday, callers show a plain date instead.
const RELATIVE_LIMIT = 3 * DAY;

// Chrome ships no Luxembourgish relative-time data (it falls back to the
// system language), so those labels are built here.
function luxembourgishLabel(elapsed: number): string {
  if (elapsed < MINUTE) return 'elo';
  if (elapsed < HOUR) return `virun ${Math.floor(elapsed / MINUTE)} Min.`;
  if (elapsed < DAY) return `virun ${Math.floor(elapsed / HOUR)} St.`;
  const days = Math.floor(elapsed / DAY);
  return days === 1 ? 'gëschter' : `virun ${days} D.`;
}

/**
 * "il y a 2 h", "hier", "2 hr. ago"… in the current UI language, through
 * Intl.RelativeTimeFormat. Returns null from three days on (past "avant-hier"),
 * so the template can fall back to a plain date. Pass the current time (see nowSignal) so the label
 * moves on while the page stays open:
 * `date | relativeTime : now()`.
 */
@Pipe({ name: 'relativeTime', pure: false, standalone: true })
export class RelativeTimePipe implements PipeTransform, OnDestroy {
  private translate = inject(TranslateService);
  private ref = inject(ChangeDetectorRef);
  private sub?: Subscription;

  transform(value: DateInput, now: number = Date.now()): string | null {
    this.ensureSubscribed();
    if (value === null || value === undefined || value === '') return null;
    const elapsed = Math.max(0, now - new Date(value).getTime());
    if (elapsed >= RELATIVE_LIMIT) return null;

    const lang =
      this.translate.getCurrentLang() ||
      this.translate.getFallbackLang() ||
      'en';
    if (lang === 'lb') return luxembourgishLabel(elapsed);

    const format = new Intl.RelativeTimeFormat(lang, {
      numeric: 'auto',
      style: 'short',
    });
    if (elapsed < MINUTE) return format.format(0, 'second');
    if (elapsed < HOUR)
      return format.format(-Math.floor(elapsed / MINUTE), 'minute');
    if (elapsed < DAY)
      return format.format(-Math.floor(elapsed / HOUR), 'hour');
    return format.format(-Math.floor(elapsed / DAY), 'day');
  }

  ngOnDestroy(): void {
    this.sub?.unsubscribe();
  }

  private ensureSubscribed(): void {
    if (this.sub) return;
    this.sub = this.translate.onLangChange.subscribe(() =>
      this.ref.markForCheck()
    );
  }
}
