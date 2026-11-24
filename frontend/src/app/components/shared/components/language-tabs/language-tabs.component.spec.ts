import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';

import { LanguageTabsComponent } from './language-tabs.component';
import { InterfaceLanguage } from '../../../../core/interface-language';

// A parent whose panel shows the selected language, as the editors do.
@Component({
  imports: [LanguageTabsComponent],
  template: `
    <app-language-tabs
      [(language)]="language"
      [filled]="['fr']"
      [disabled]="false"
      [sameForAll]="sameForAll()"
      (sameForAllChange)="sameForAll.set($event)"
      [uniform]="true"
      [modeLocked]="false"
    >
      <ng-template #languagePanel>
        <p class="panel-text">text in {{ language() }}</p>
      </ng-template>
    </app-language-tabs>
  `,
})
class HostComponent {
  language = signal<InterfaceLanguage>('fr');
  sameForAll = signal(false);
}

function press(target: HTMLElement, key: string): void {
  target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
}

describe('LanguageTabsComponent', () => {
  let fixture: ComponentFixture<HostComponent>;
  let host: HTMLElement;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [HostComponent],
      providers: [provideTranslateService({ fallbackLang: 'en', lang: 'en' })],
    }).compileComponents();
    fixture = TestBed.createComponent(HostComponent);
    host = fixture.nativeElement;
    document.body.appendChild(host);
    fixture.detectChanges();
    await fixture.whenStable();
    // the tabs settle their selection after the first render
    fixture.detectChanges();
  });

  afterEach(() => host.remove());

  it('moves between languages with the arrow keys and shows the panel of the selected one', async () => {
    const tabs = Array.from(host.querySelectorAll<HTMLElement>('[role="tab"]'));
    expect(tabs.map((tab) => tab.getAttribute('aria-selected'))).toEqual(['true', 'false', 'false', 'false']);
    expect(Array.from(host.querySelectorAll('.panel-text')).map((p) => p.textContent)).toEqual(['text in fr']);

    tabs[0].focus();
    press(tabs[0], 'ArrowRight');
    fixture.detectChanges();
    await fixture.whenStable();

    expect(fixture.componentInstance.language()).toBe('de');
    expect(document.activeElement).toBe(tabs[1]);
    expect(Array.from(host.querySelectorAll('.panel-text')).map((p) => p.textContent)).toEqual(['text in de']);
    // the empty language says so in its panel
    expect(host.querySelector('.language-empty')).not.toBeNull();
  });

  it('shows the panel without tabs for one text in every language', async () => {
    fixture.componentInstance.sameForAll.set(true);
    fixture.detectChanges();
    await fixture.whenStable();

    expect(host.querySelector('[role="tab"]')).toBeNull();
    expect(Array.from(host.querySelectorAll('.panel-text')).map((p) => p.textContent)).toEqual(['text in fr']);
  });
});
