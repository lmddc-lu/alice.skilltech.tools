import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { AppComponent } from './app.component';

describe('AppComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AppComponent],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
      ],
    }).compileComponents();
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    expect(app).toBeTruthy();
  });

  it(`should have the 'frontend' title`, () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    expect(app.title).toEqual('frontend');
  });

  describe('startup language', () => {
    const startWith = (browserLanguages: string[]): string | null => {
      spyOnProperty(navigator, 'languages', 'get').and.returnValue(browserLanguages);
      TestBed.createComponent(AppComponent);
      return TestBed.inject(TranslateService).getCurrentLang();
    };

    beforeEach(() => localStorage.removeItem('selectedLanguage'));
    afterEach(() => localStorage.removeItem('selectedLanguage'));

    it('follows the first browser language the interface exists in', () => {
      expect(startWith(['pt-BR', 'de-LU', 'en'])).toBe('de');
      expect(localStorage.getItem('selectedLanguage')).toBeNull();
    });

    it('is French when the interface exists in none of the browser languages', () => {
      expect(startWith(['pt-BR', 'it'])).toBe('fr');
    });

    it('keeps the language picked in the selector over the browser', () => {
      localStorage.setItem('selectedLanguage', 'lb');
      expect(startWith(['de-LU', 'en'])).toBe('lb');
    });
  });
});
