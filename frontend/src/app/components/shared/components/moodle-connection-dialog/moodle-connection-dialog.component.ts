import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { HttpErrorResponse } from '@angular/common/http';
import { Observable } from 'rxjs';
import { LibraryService } from '../../../../services/library/library.service';
import { MoodleConnection } from '../../../../interfaces/library-i';
import { ModalDialogDirective } from '../../../../core/modal-dialog.directive';
import { _IdGenerator } from '@angular/cdk/a11y';

// Adds a Moodle connection to the library, or edits `connection`. The URL is
// shown read-only when editing: the backend only renames a connection or
// rotates its token. The token field starts empty and keeps the current
// token unless filled.
@Component({
  selector: 'app-moodle-connection-dialog',
  imports: [FormsModule, TranslatePipe, ModalDialogDirective],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './moodle-connection-dialog.component.html',
  styles: `
    .connection-dialog {
      max-width: 480px;
    }

    .connection-form {
      display: flex;
      flex-direction: column;
      gap: 16px;
    }

    .connection-error {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 0.85rem;
      color: var(--error-color);
    }
  `,
})
export class MoodleConnectionDialogComponent {
  private libraryService = inject(LibraryService);
  private translate = inject(TranslateService);

  // null adds a new connection
  connection = input.required<MoodleConnection | null>();

  saved = output<void>();
  closed = output<void>();

  name = linkedSignal(() => this.connection()?.name ?? '');
  url = linkedSignal(() => this.connection()?.domain ?? '');
  token = signal('');
  saving = signal(false);
  error = signal<string | null>(null);

  titleId = inject(_IdGenerator).getId('moodle-connection-dialog-title-');

  canCreate = computed(
    () =>
      this.name().trim() !== '' &&
      this.url().trim() !== '' &&
      this.token().trim() !== ''
  );

  canUpdate = computed(() => {
    const connection = this.connection();
    if (connection === null) return false;
    const name = this.name().trim();
    return (
      name !== '' && (name !== connection.name || this.token().trim() !== '')
    );
  });

  create(): void {
    if (!this.canCreate() || this.saving()) return;
    this.submit(
      this.libraryService.createMoodleConnection(
        this.name().trim(),
        this.url().trim(),
        this.token().trim()
      ),
      'library.connectionCreateError'
    );
  }

  update(): void {
    const connection = this.connection();
    if (connection === null || !this.canUpdate() || this.saving()) return;
    const name = this.name().trim();
    const token = this.token().trim();
    this.submit(
      this.libraryService.updateMoodleConnection(connection.id, {
        ...(name !== connection.name ? { name } : {}),
        ...(token !== '' ? { token } : {}),
      }),
      'library.connectionUpdateError'
    );
  }

  private submit(request: Observable<unknown>, errorKey: string): void {
    this.saving.set(true);
    this.error.set(null);
    request.subscribe({
      next: () => {
        this.saving.set(false);
        this.saved.emit();
      },
      error: (err: HttpErrorResponse) => {
        console.error('Failed to save Moodle connection:', err);
        const detail = err.error?.detail;
        this.error.set(
          detail && typeof detail === 'object' && detail.error
            ? detail.error
            : this.translate.instant(errorKey)
        );
        this.saving.set(false);
      },
    });
  }
}
