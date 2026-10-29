import {
  ChangeDetectorRef,
  OnDestroy,
  Pipe,
  PipeTransform,
  inject,
} from '@angular/core';
import { formatDate } from '@angular/common';
import { TranslateService } from '@ngx-translate/core';
import { Subscription } from 'rxjs';

type DateInput = Date | string | number | null | undefined;

/**
 * Formats a date in the current UI language, like Angular's `date` pipe.
 * LOCALE_ID is fixed at bootstrap, so this pipe reads the ngx-translate
 * language instead and re-renders when it changes. Locale data for every
 * supported language must be registered (see app.config.ts).
 */
@Pipe({ name: 'localizedDate', pure: false, standalone: true })
export class LocalizedDatePipe implements PipeTransform, OnDestroy {
  private translate = inject(TranslateService);
  private ref = inject(ChangeDetectorRef);
  private sub?: Subscription;
  private lastValue: string | null = null;
  private lastInput: DateInput = undefined;
  private lastFormat = '';
  private lastLang = '';

  transform(value: DateInput, format: string): string | null {
    this.ensureSubscribed();
    const lang =
      this.translate.getCurrentLang() ||
      this.translate.getFallbackLang() ||
      'en';
    if (
      value === this.lastInput &&
      format === this.lastFormat &&
      lang === this.lastLang
    ) {
      return this.lastValue;
    }
    this.lastInput = value;
    this.lastFormat = format;
    this.lastLang = lang;
    this.lastValue =
      value === null || value === undefined || value === ''
        ? null
        : formatDate(value, format, lang);
    return this.lastValue;
  }

  ngOnDestroy(): void {
    this.sub?.unsubscribe();
  }

  private ensureSubscribed(): void {
    if (this.sub) return;
    this.sub = this.translate.onLangChange.subscribe(() => {
      this.lastLang = '';
      this.ref.markForCheck();
    });
  }
}
