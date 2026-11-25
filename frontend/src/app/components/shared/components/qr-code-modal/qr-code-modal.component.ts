import {
  Component,
  ChangeDetectionStrategy,
  input,
  output,
  inject,
} from '@angular/core';
import { _IdGenerator } from '@angular/cdk/a11y';
import { TranslatePipe } from '@ngx-translate/core';
import { QRCodeComponent } from 'angularx-qrcode';
import { ModalDialogDirective } from '../../../../core/modal-dialog.directive';

@Component({
  selector: 'app-qr-code-modal',
  imports: [TranslatePipe, QRCodeComponent, ModalDialogDirective],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <dialog
      appModalDialog
      class="modal-container qr-modal"
      [attr.aria-labelledby]="titleId"
      (dismissed)="closed.emit()"
    >
      <div class="modal-header">
        <h2 [id]="titleId">{{ "editChatbot.qrCodeTitle" | translate }}</h2>
        <button
          type="button"
          class="close-button"
          [attr.aria-label]="'editChatbot.close' | translate"
          (click)="closed.emit()"
        >
          <svg
            width="24"
            height="24"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            aria-hidden="true"
          >
            <path d="M18 6L6 18M6 6l12 12" />
          </svg>
        </button>
      </div>

      <div class="modal-content qr-content">
        <div class="qr-code-container">
          <qrcode
            [qrdata]="chatbotUrl()"
            [width]="256"
            [errorCorrectionLevel]="'M'"
            [imageSrc]="'favicon.ico'"
          ></qrcode>
        </div>

        <div class="qr-info">
          <p class="qr-description">
            {{ "editChatbot.qrCodeDescription" | translate }}
          </p>
          <div class="qr-url">
            <code>{{ chatbotUrl() }}</code>
          </div>
        </div>
      </div>

      <div class="modal-footer">
        <button
          class="btn btn-secondary"
          (click)="downloadQRCode()"
          type="button"
        >
          {{ "editChatbot.downloadQR" | translate }}
          <img
            src="/icons/download.svg"
            alt=""
            width="20"
            height="20"
          />
        </button>
        <button
          class="btn btn-primary"
          (click)="closed.emit()"
          type="button"
        >
          {{ "editChatbot.close" | translate }}
        </button>
      </div>
    </dialog>
  `,
})
export class QrCodeModalComponent {
  chatbotUrl = input.required<string>();
  chatbotName = input.required<string>();

  closed = output<void>();

  titleId = inject(_IdGenerator).getId('qr-code-modal-title-');

  downloadQRCode(): void {
    const qrElement = document.querySelector(
      '.qr-code-container canvas'
    ) as HTMLCanvasElement;
    if (qrElement) {
      const url = qrElement.toDataURL('image/png');
      const link = document.createElement('a');
      link.href = url;
      link.download = `${this.chatbotName() || 'chatbot'}-qr-code.png`;
      link.click();
    }
  }
}
