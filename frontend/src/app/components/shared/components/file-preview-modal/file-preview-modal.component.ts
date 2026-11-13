import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
} from '@angular/core';
import { DomSanitizer, SafeResourceUrl } from '@angular/platform-browser';
import { CdkTrapFocus, _IdGenerator } from '@angular/cdk/a11y';
import { TranslatePipe } from '@ngx-translate/core';

// Extensions the API serves inline (see api/app/api_v2/file_streaming.py).
// Other types are sent as attachments, so an iframe would only download them.
const PREVIEWABLE_EXTENSIONS = [
  'pdf',
  'txt',
  'md',
  'tex',
  'html',
  'htm',
  'csv',
  'png',
  'jpg',
  'jpeg',
  'webp',
  'bmp',
];

// File shown in the modal: its name and the API URL serving it.
export interface FilePreview {
  fileName: string;
  url: string;
}

export function isPreviewableFile(fileName: string): boolean {
  const extension = fileName.split('.').pop()?.toLowerCase() ?? '';
  return PREVIEWABLE_EXTENSIONS.includes(extension);
}

// Modal showing a stored file in an iframe, with open-in-new-tab, download and
// close actions in a single header bar. Types the browser cannot render get a
// compact dialog with a message and the download.
@Component({
  selector: 'app-file-preview-modal',
  imports: [CdkTrapFocus, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div
      class="modal-overlay file-preview-overlay"
      tabindex="-1"
      (click)="closed.emit()"
      (keydown.escape)="closed.emit()"
    >
      <div
        class="modal-container file-preview-modal"
        [class.unavailable]="!previewable()"
        role="dialog"
        aria-modal="true"
        [attr.aria-labelledby]="titleId"
        tabindex="-1"
        cdkTrapFocus
        cdkTrapFocusAutoCapture
        (click)="$event.stopPropagation()"
        (keydown.escape)="closed.emit()"
      >
        <div class="modal-header">
          <h2 [id]="titleId" [title]="fileName()">{{ fileName() }}</h2>
          <div class="header-actions">
            @if (previewable()) {
            <a
              class="header-action"
              [href]="url()"
              target="_blank"
              rel="noopener"
              [title]="'filePreview.openInNewTab' | translate"
              [attr.aria-label]="'filePreview.openInNewTab' | translate"
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
                <path d="M15 3h6v6M10 14L21 3" />
              </svg>
            </a>
            <a
              class="header-action"
              [href]="url()"
              [attr.download]="fileName()"
              [title]="'filePreview.download' | translate"
              [attr.aria-label]="'filePreview.download' | translate"
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                <path d="M7 10l5 5 5-5M12 15V3" />
              </svg>
            </a>
            <span class="header-divider" aria-hidden="true"></span>
            }
            <button
              type="button"
              class="header-action"
              [title]="'filePreview.close' | translate"
              [attr.aria-label]="'filePreview.close' | translate"
              (click)="closed.emit()"
            >
              <svg
                width="20"
                height="20"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                aria-hidden="true"
              >
                <path d="M18 6L6 18M6 6l12 12" />
              </svg>
            </button>
          </div>
        </div>

        <div class="modal-content">
          @if (previewable()) {
          <iframe [src]="frameUrl()" [title]="fileName()"></iframe>
          } @else {
          <div class="preview-unavailable">
            <p>{{ 'filePreview.unavailable' | translate }}</p>
            <a class="btn btn-primary" [href]="url()" [attr.download]="fileName()">
              {{ 'filePreview.download' | translate }}
            </a>
          </div>
          }
        </div>
      </div>
    </div>
  `,
  styles: `
    // opens above the sources picker, which is itself a modal
    .file-preview-overlay {
      z-index: 1100;
    }

    // the edit page restyles .modal-container, .modal-header and
    // .modal-content for its own dialogs; the selectors below are specific
    // enough to keep this layout wherever the modal opens

    // previewable files fill the overlay, so the file gets the space
    .modal-container.file-preview-modal {
      max-width: 1200px;
      height: 100%;
      max-height: none;
      overflow: hidden;
    }

    // types the browser cannot show only need room for the message
    .modal-container.file-preview-modal.unavailable {
      max-width: 480px;
      height: auto;
    }

    .file-preview-modal .modal-header {
      gap: 1rem;
      padding: 0.375rem 0.5rem 0.375rem 1.25rem;
    }

    .file-preview-modal .modal-header h2 {
      min-width: 0;
      font-size: 1rem;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .header-actions {
      display: flex;
      flex-shrink: 0;
      align-items: center;
      gap: 0.25rem;
    }

    .header-action {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 2.25rem;
      height: 2.25rem;
      border: none;
      border-radius: 8px;
      background: transparent;
      color: var(--gray-600, #6b7280);
      cursor: pointer;
      transition: background-color 0.15s;

      &:hover {
        background-color: var(--gray-100, #f3f4f6);
        color: var(--gray-900, #111827);
      }
    }

    .header-divider {
      width: 1px;
      height: 1.25rem;
      margin: 0 0.25rem;
      background-color: var(--gray-200, #e5e7eb);
    }

    .file-preview-modal .modal-content {
      display: flex;
      flex-direction: column;
      gap: 0;
      padding: 0;
      overflow: hidden;
    }

    iframe {
      flex: 1;
      width: 100%;
      border: none;
      background: var(--white, #fff);
    }

    .preview-unavailable {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 1.25rem;
      padding: 2rem 1.5rem;
      text-align: center;

      p {
        margin: 0;
        color: var(--gray-700);
      }
    }
  `,
})
export class FilePreviewModalComponent {
  fileName = input.required<string>();
  // Same-origin API URL serving the file (inline for previewable types).
  url = input.required<string>();

  closed = output<void>();

  private sanitizer = inject(DomSanitizer);
  private idGenerator = inject(_IdGenerator);
  titleId = this.idGenerator.getId('file-preview-title-');

  previewable = computed(() => isPreviewableFile(this.fileName()));
  frameUrl = computed<SafeResourceUrl>(() =>
    this.sanitizer.bypassSecurityTrustResourceUrl(this.url())
  );
}
