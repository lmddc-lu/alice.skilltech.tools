import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { signal } from '@angular/core';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';

import { WelcomeComponent } from './welcome.component';
import { AuthService } from '../../../services/core/auth.service';

describe('WelcomeComponent', () => {
  let fixture: ComponentFixture<WelcomeComponent>;
  // The real login() navigates the browser away, which would reload Karma.
  const auth = {
    isAuthenticated: signal(false).asReadonly(),
    login: jasmine.createSpy('login'),
  };

  beforeEach(async () => {
    auth.login.calls.reset();
    await TestBed.configureTestingModule({
      imports: [WelcomeComponent],
      providers: [
        provideRouter([]),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
        { provide: AuthService, useValue: auth },
      ],
    })
    .compileComponents();

    fixture = TestBed.createComponent(WelcomeComponent);
  });

  it('sends an anonymous visitor to the login page', fakeAsync(() => {
    fixture.detectChanges();
    tick(100);
    expect(auth.login).toHaveBeenCalledTimes(1);
  }));
});
