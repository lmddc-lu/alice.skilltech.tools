import { DestroyRef, Directive, ElementRef, afterNextRender, inject, output } from '@angular/core';

// Opens its <dialog> host as a native modal (showModal) once rendered. The
// browser then provides the top layer, the inert page behind, focus
// containment and Escape / back-gesture handling. The component stays in
// charge of the dialog's life: Escape, the back gesture and a click on the
// backdrop emit `dismissed`, and the component removes the dialog (@if), as
// its own close buttons do. It can also ignore `dismissed`, e.g. while saving.
//
// The host is the visible box: give it the box classes (e.g.
// .modal-container) and aria-labelledby. Global styles for
// `dialog.app-modal` live in styles.scss.
@Directive({
  selector: 'dialog[appModalDialog]',
  host: {
    class: 'app-modal',
    '(keydown.escape)': 'keepEscapeInside($event)',
    '(cancel)': 'onCancel($event)',
    '(close)': 'dismissed.emit()',
    '(pointerdown)': 'onPointerDown($event)',
    '(click)': 'onClick($event)',
  },
})
export class ModalDialogDirective {
  readonly dismissed = output<void>();

  private readonly dialog: HTMLDialogElement = inject<ElementRef<HTMLDialogElement>>(ElementRef).nativeElement;
  // Focused when the dialog opened; focused again when the dialog is removed.
  private readonly opener: Element | null = document.activeElement;
  // A backdrop click counts only when the press also started on the
  // backdrop, so selecting text inside and releasing outside does not close.
  private pressStartedOnBackdrop = false;

  constructor() {
    afterNextRender(() => {
      if (!this.dialog.isConnected) {
        throw new Error('appModalDialog: the <dialog> is not in the document, so showModal() cannot open it');
      }
      this.dialog.showModal();
    });
    // The component removes the dialog (@if) instead of closing it. Closing it
    // here, while it is still in the page, ends the modal state (the opener
    // is no longer inert) and lets the browser return focus to the opener.
    // When focus still ends up on the body, the opener is focused here.
    inject(DestroyRef).onDestroy(() => {
      if (this.dialog.open) this.dialog.close();
      const focusLost = document.activeElement === null || document.activeElement === document.body;
      if (focusLost && this.opener instanceof HTMLElement && this.opener.isConnected) {
        this.opener.focus();
      }
    });
  }

  // A dialog can open inside an overlay that also closes on Escape (the
  // source picker): the key must not reach it. The browser still turns the
  // key into a `cancel` event for this dialog.
  protected keepEscapeInside(event: Event): void {
    event.stopPropagation();
  }

  // The component decides whether the dialog goes away; the browser must not
  // close it on its own.
  protected onCancel(event: Event): void {
    event.preventDefault();
    this.dismissed.emit();
  }

  protected onPointerDown(event: PointerEvent): void {
    this.pressStartedOnBackdrop = this.isOnBackdrop(event);
  }

  protected onClick(event: MouseEvent): void {
    if (this.pressStartedOnBackdrop && this.isOnBackdrop(event)) {
      this.dismissed.emit();
    }
    this.pressStartedOnBackdrop = false;
  }

  // Clicks on ::backdrop target the dialog itself, outside its box.
  private isOnBackdrop(event: MouseEvent): boolean {
    if (event.target !== this.dialog) return false;
    const box = this.dialog.getBoundingClientRect();
    return (
      event.clientX < box.left ||
      event.clientX > box.right ||
      event.clientY < box.top ||
      event.clientY > box.bottom
    );
  }
}
