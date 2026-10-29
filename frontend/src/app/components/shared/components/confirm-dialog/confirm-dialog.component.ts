import {
  ChangeDetectionStrategy,
  Component,
  inject,
  input,
  output,
} from '@angular/core';
import { _IdGenerator } from '@angular/cdk/a11y';
import { ModalDialogDirective } from '../../../../core/modal-dialog.directive';

// Modal that asks the user to confirm an action before it runs. Extra
// details go in the projected content, below the message. A native modal
// <dialog>, so it opens in the top layer above any dialog already open
// (e.g. a text entry being saved) instead of under it.
@Component({
  selector: 'app-confirm-dialog',
  imports: [ModalDialogDirective],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <dialog
      appModalDialog
      class="modal-container confirm-dialog"
      role="alertdialog"
      [attr.aria-labelledby]="titleId"
      [attr.aria-describedby]="messageId"
      (dismissed)="cancelled.emit()"
    >
      <div class="modal-header">
        <h2 [id]="titleId">{{ title() }}</h2>
      </div>

      <div class="modal-content">
        <p [id]="messageId">{{ message() }}</p>
        <ng-content />
      </div>

      <div class="modal-footer">
        <button type="button" class="btn btn-secondary" (click)="cancelled.emit()">
          {{ cancelLabel() }}
        </button>
        <button type="button" class="btn" [class]="confirmClass()" (click)="confirmed.emit()">
          {{ confirmLabel() }}
        </button>
      </div>
    </dialog>
  `,
  styles: `
    .confirm-dialog {
      max-width: 460px;
    }

    // the edit page restyles .modal-header, .modal-content and .modal-footer
    // for its own dialogs; this one keeps the generic layout wherever it opens
    .confirm-dialog .modal-header {
      padding: 1.25rem 1.5rem;
    }

    .confirm-dialog .modal-header h2 {
      font-size: 1.125rem;
    }

    .confirm-dialog .modal-content {
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
      padding: 1.25rem 1.5rem;
    }

    .confirm-dialog .modal-footer {
      justify-content: flex-end;
    }

    p {
      margin: 0;
      font-size: 0.9rem;
      line-height: 1.5;
      color: var(--gray-700);
    }
  `,
})
export class ConfirmDialogComponent {
  title = input.required<string>();
  message = input.required<string>();
  cancelLabel = input.required<string>();
  confirmLabel = input.required<string>();
  // solid style of the confirm button: primary, or error for destructive actions
  confirmClass = input.required<'btn-primary' | 'btn-error'>();

  confirmed = output<void>();
  cancelled = output<void>();

  private idGenerator = inject(_IdGenerator);
  titleId = this.idGenerator.getId('confirm-dialog-title-');
  messageId = this.idGenerator.getId('confirm-dialog-message-');
}
