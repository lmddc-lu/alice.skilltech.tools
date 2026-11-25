import { ChangeDetectionStrategy, Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ModalDialogDirective } from './modal-dialog.directive';

// A page with an opener, and a dialog inside an overlay that also closes on
// Escape, as the source picker does around the library dialogs.
@Component({
  imports: [ModalDialogDirective],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button type="button" id="opener" (click)="open.set(true)">Open</button>
    <div class="outer" tabindex="-1" (keydown.escape)="outerEscapes = outerEscapes + 1">
      @if (open()) {
      <dialog appModalDialog aria-label="Test" (dismissed)="dismissals = dismissals + 1; open.set(false)">
        <button type="button" id="inside">Inside</button>
      </dialog>
      }
    </div>
  `,
})
class HostComponent {
  open = signal(false);
  dismissals = 0;
  outerEscapes = 0;
}

describe('ModalDialogDirective', () => {
  function openDialog() {
    const fixture = TestBed.createComponent(HostComponent);
    fixture.detectChanges();
    const host: HTMLElement = fixture.nativeElement;
    document.body.appendChild(host);
    const opener = host.querySelector<HTMLButtonElement>('#opener')!;
    opener.focus();
    opener.click();
    fixture.detectChanges();
    // showModal() runs after render
    TestBed.tick();
    const dialog = host.querySelector('dialog')!;
    return { fixture, host, opener, dialog };
  }

  it('opens as a modal and moves focus inside', () => {
    const { host, dialog } = openDialog();

    expect(dialog.open).toBeTrue();
    expect(dialog.matches(':modal')).toBeTrue();
    expect(dialog.contains(document.activeElement)).toBeTrue();
    host.remove();
  });

  it('turns Escape into a dismissal that stays inside the dialog and returns focus to the opener', () => {
    const { fixture, host, opener, dialog } = openDialog();
    const component = fixture.componentInstance;

    host.querySelector<HTMLButtonElement>('#inside')!.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })
    );
    expect(component.outerEscapes).toBe(0);

    // the browser follows the Escape key with a cancel event on the dialog
    const cancel = new Event('cancel', { cancelable: true });
    dialog.dispatchEvent(cancel);
    expect(cancel.defaultPrevented).toBeTrue();
    fixture.detectChanges();

    expect(component.dismissals).toBe(1);
    expect(host.querySelector('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);
    host.remove();
  });

  it('dismisses on a click on the backdrop but not inside the box', () => {
    const { fixture, host, dialog } = openDialog();
    const component = fixture.componentInstance;
    const box = dialog.getBoundingClientRect();
    const at = (x: number, y: number, type: string) =>
      dialog.dispatchEvent(new MouseEvent(type, { bubbles: true, clientX: x, clientY: y }));

    // inside the box: press and release
    at(box.left + 1, box.top + 1, 'pointerdown');
    at(box.left + 1, box.top + 1, 'click');
    expect(component.dismissals).toBe(0);

    // pressed inside, released on the backdrop (e.g. selecting text)
    at(box.left + 1, box.top + 1, 'pointerdown');
    at(box.left - 5, box.top - 5, 'click');
    expect(component.dismissals).toBe(0);

    // pressed and released on the backdrop
    at(box.left - 5, box.top - 5, 'pointerdown');
    at(box.left - 5, box.top - 5, 'click');
    expect(component.dismissals).toBe(1);
    fixture.detectChanges();
    host.remove();
  });
});
