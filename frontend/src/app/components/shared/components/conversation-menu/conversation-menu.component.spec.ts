import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MenuItem } from '@angular/aria/menu';
import { provideTranslateService } from '@ngx-translate/core';

import { ConversationMenuComponent } from './conversation-menu.component';

// A parent that adds one item of its own, as the chat and the room view do.
@Component({
  imports: [ConversationMenuComponent, MenuItem],
  template: `
    <app-conversation-menu
      title="Chat"
      assistantLabel="Bot"
      userLabel="You"
      [messages]="[]"
      [printSource]="null"
      [exportDisabled]="true"
      (itemSelected)="picked.push($event)"
    >
      <ng-template #extraItems>
        <div ngMenuItem value="clear" class="danger">Clear</div>
      </ng-template>
    </app-conversation-menu>
  `,
})
class HostComponent {
  picked: string[] = [];
}

function items(host: HTMLElement): HTMLElement[] {
  return Array.from(host.querySelectorAll<HTMLElement>('[ngMenuItem]'));
}

function press(target: HTMLElement, key: string): void {
  target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
}

describe('ConversationMenuComponent', () => {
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
  });

  afterEach(() => host.remove());

  it('lists the parent items after the export ones and hands their value back', async () => {
    host.querySelector<HTMLButtonElement>('.conversation-menu-trigger')!.click();
    fixture.detectChanges();
    await fixture.whenStable();

    expect(items(host).map((item) => item.textContent!.trim())).toEqual([
      'chat.export.markdown',
      'chat.export.pdf',
      'Clear',
    ]);
    // the export items are disabled but still reachable, like any menu item
    expect(items(host)[0].getAttribute('aria-disabled')).toBe('true');

    // End reaches the parent item: it belongs to the same menu
    const menu = host.querySelector<HTMLElement>('[ngMenu]')!;
    press(menu, 'End');
    fixture.detectChanges();
    expect(document.activeElement).toBe(items(host)[2]);

    press(menu, 'Enter');
    fixture.detectChanges();
    expect(fixture.componentInstance.picked).toEqual(['clear']);
    expect(menu.getAttribute('data-visible')).toBe('false');
  });
});
