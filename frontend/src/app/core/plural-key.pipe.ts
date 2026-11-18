import {
  ChangeDetectorRef,
  OnDestroy,
  Pipe,
  PipeTransform,
  inject,
} from '@angular/core';
import { TranslateService } from '@ngx-translate/core';
import { Subscription } from 'rxjs';

/**
 * Picks the singular or plural child of a translation key for a count, by
 * the plural rules of the current UI language (French reads 0 as singular,
 * English does not). The key holds `one` and `other` children; every other
 * CLDR category maps to `other`, since the supported languages need only two
 * forms. Chain it before `translate`:
 * `'sessions.card.rooms' | pluralKey : n | translate : { count: n }`.
 */
@Pipe({ name: 'pluralKey', pure: false, standalone: true })
export class PluralKeyPipe implements PipeTransform, OnDestroy {
  private translate = inject(TranslateService);
  private ref = inject(ChangeDetectorRef);
  private sub?: Subscription;
  private rules: Intl.PluralRules | null = null;
  private rulesLang = '';

  transform(key: string, count: number): string {
    this.ensureSubscribed();
    const lang =
      this.translate.getCurrentLang() ||
      this.translate.getFallbackLang() ||
      'en';
    if (!this.rules || lang !== this.rulesLang) {
      this.rules = new Intl.PluralRules(lang);
      this.rulesLang = lang;
    }
    return `${key}.${this.rules.select(count) === 'one' ? 'one' : 'other'}`;
  }

  ngOnDestroy(): void {
    this.sub?.unsubscribe();
  }

  private ensureSubscribed(): void {
    if (this.sub) return;
    this.sub = this.translate.onLangChange.subscribe(() => this.ref.markForCheck());
  }
}
