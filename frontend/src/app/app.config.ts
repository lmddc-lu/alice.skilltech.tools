import { ApplicationConfig, provideZoneChangeDetection } from '@angular/core';
import { provideRouter } from '@angular/router';

import { routes } from './app.routes';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import {
  provideTranslateService,
} from '@ngx-translate/core';
import { provideTranslateHttpLoader } from '@ngx-translate/http-loader';
import { authInterceptor } from './interceptors/auth.interceptor';
import {
  provideMarkdown,
  KATEX_OPTIONS,
  MARKED_EXTENSIONS,
  MERMAID_OPTIONS,
  SANITIZE,
} from 'ngx-markdown';
import { LOCALE_ID } from '@angular/core';
import { registerLocaleData } from '@angular/common';
import localeDe from '@angular/common/locales/de';
import localeFr from '@angular/common/locales/fr';
import localeLb from '@angular/common/locales/lb';
import { escapeRawHtml, sanitizeMarkdownHtml } from './core/markdown-safety';

// Locale data for the UI languages, used by LocalizedDatePipe. English ships with Angular.
registerLocaleData(localeDe);
registerLocaleData(localeFr);
registerLocaleData(localeLb);

export const appConfig: ApplicationConfig = {
  providers: [
    provideZoneChangeDetection({ eventCoalescing: true }),
    provideRouter(routes),
    provideHttpClient(withInterceptors([authInterceptor])),
    provideTranslateService({
      loader: provideTranslateHttpLoader({
        prefix: './i18n/',
        suffix: '.json',
        enforceLoading: true,
        // A failed fetch errors instead of loading the language as empty, so
        // the service-level retry below can try again.
        failOnError: true,
      }),
      fallbackLang: 'en',
      lang: 'en',
      retry: { count: 3, delay: 1000 },
    }),
    provideMarkdown({
      // Raw HTML in message text renders as text (see core/markdown-safety.ts).
      markedExtensions: [
        { provide: MARKED_EXTENSIONS, useValue: escapeRawHtml, multi: true },
      ],
      // DOMPurify keeps KaTeX's inline styles; Angular's default sanitizer drops them.
      sanitize: {
        provide: SANITIZE,
        useValue: sanitizeMarkdownHtml,
      },
      // throwOnError:false so malformed LaTeX in model output renders as text
      // instead of breaking the whole message. nonStandard:true lets `$...$`
      // render even when it hugs punctuation like parentheses (e.g. "($h$)"),
      // which the default rule rejects because it requires surrounding whitespace.
      katexOptions: {
        provide: KATEX_OPTIONS,
        useValue: { throwOnError: false, nonStandard: true },
      },
      // startOnLoad:false because ngx-markdown drives mermaid.run() itself;
      // strict security since diagram source comes from untrusted model output.
      mermaidOptions: {
        provide: MERMAID_OPTIONS,
        useValue: { startOnLoad: false, securityLevel: 'strict' },
      },
    }),
    {provide: LOCALE_ID, useValue: 'fr-FR'}
  ],
};
