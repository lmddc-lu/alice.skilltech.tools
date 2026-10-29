import { ChangeDetectorRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';

import { RelativeTimePipe } from './relative-time.pipe';

describe('RelativeTimePipe', () => {
  const now = new Date('2026-10-21T12:00:00Z').getTime();
  let pipe: RelativeTimePipe;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
        { provide: ChangeDetectorRef, useValue: { markForCheck: () => undefined } },
        RelativeTimePipe,
      ],
    });
    TestBed.inject(TranslateService).use('en');
    pipe = TestBed.inject(RelativeTimePipe);
  });

  afterEach(() => pipe.ngOnDestroy());

  it('says "now" under a minute', () => {
    expect(pipe.transform(now - 30_000, now)).toBe('now');
  });

  it('counts minutes, hours and days', () => {
    expect(pipe.transform(now - 5 * 60_000, now)).toBe('5 min. ago');
    expect(pipe.transform(now - 2 * 3_600_000, now)).toBe('2 hr. ago');
    expect(pipe.transform(now - 24 * 3_600_000, now)).toBe('yesterday');
  });

  it('returns null from three days on, so the caller shows the date', () => {
    expect(pipe.transform(now - 2 * 24 * 3_600_000, now)).toBe('2 days ago');
    expect(pipe.transform(now - 3 * 24 * 3_600_000, now)).toBeNull();
  });

  it('builds the Luxembourgish labels itself', () => {
    TestBed.inject(TranslateService).use('lb');
    expect(pipe.transform(now - 30_000, now)).toBe('elo');
    expect(pipe.transform(now - 5 * 60_000, now)).toBe('virun 5 Min.');
    expect(pipe.transform(now - 24 * 3_600_000, now)).toBe('gëschter');
  });

  it('returns null without a date', () => {
    expect(pipe.transform(null, now)).toBeNull();
  });
});
