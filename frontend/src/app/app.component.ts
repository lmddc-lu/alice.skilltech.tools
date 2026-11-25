import { ChangeDetectionStrategy, Component, Type, inject } from '@angular/core';
import { DOCUMENT, NgComponentOutlet } from '@angular/common';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterOutlet } from '@angular/router';
import { TranslateService } from '@ngx-translate/core';
import { DEV_PANEL_COMPONENT } from './core/dev-panel.token';
import { browserInterfaceLanguage } from './core/interface-language';

@Component({
  selector: 'app-root',
  templateUrl: './app.component.html',
  styleUrl: './app.component.scss',
  standalone: true,
  imports: [NgComponentOutlet, RouterOutlet],
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AppComponent {
  title = 'frontend';
  readonly devPanel: Type<unknown> | null = inject(DEV_PANEL_COMPONENT, { optional: true });
  private translate = inject(TranslateService);
  private document = inject(DOCUMENT);

  constructor() {
    // <html lang> follows the UI language, so screen readers pronounce the
    // page in the language it is shown in (the build stamps the source
    // locale, fr, into index.html).
    this.translate.onLangChange
      .pipe(takeUntilDestroyed())
      .subscribe((event) => (this.document.documentElement.lang = event.lang));
    this.initializeLanguage();
  }

  // The language picked in the language selector wins. Without one, the
  // interface follows the browser's preferred languages, and is in French
  // when it exists in none of them. Only the selector stores a language, so
  // a browser preference keeps applying until the user picks one.
  private initializeLanguage(): void {
    const supportedLanguages = ['de', 'en', 'fr', 'lb'];
    const fallbackLanguage = 'en';

    const savedLanguage = localStorage.getItem('selectedLanguage');

    this.translate.addLangs(supportedLanguages);
    this.translate.setFallbackLang(fallbackLanguage);

    if (savedLanguage && supportedLanguages.includes(savedLanguage)) {
      this.translate.use(savedLanguage);
    } else {
      this.translate.use(browserInterfaceLanguage(navigator.languages) ?? 'fr');
    }
  }
}
