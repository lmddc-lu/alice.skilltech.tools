import {
  Component,
  ElementRef,
  effect,
  input,
  output,
  signal,
  viewChild,
  ChangeDetectionStrategy,
} from '@angular/core';

import { FormsModule } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';

export type AccessDialogType =
  | 'disabled'
  | 'password'
  | 'error'
  | 'private'
  | 'loading'
  | 'processing'
  // no content linked yet: the chatbot cannot answer
  | 'empty';

@Component({
  selector: 'app-chat-access-dialog',
  standalone: true,
  imports: [FormsModule, TranslatePipe],
  template: `
    <div class="access-dialog-container">
      <div class="access-dialog">
        <div class="dialog-icon" [class]="dialogType()">
          @if (dialogType() === 'loading') {
          <div class="loading-spinner"></div>
          } @else {
          <!-- the glyph is a CSS mask chosen per dialog type -->
          <span class="dialog-icon-glyph" aria-hidden="true"></span>
          }
        </div>

        <h2 class="dialog-title">
          @switch (dialogType()) { @case ('loading') {
          {{ 'chatAccess.loading.title' | translate }}
          } @case ('processing') {
          {{ 'chatAccess.processing.title' | translate }}
          } @case ('disabled') {
          {{ 'chatAccess.disabled.title' | translate }}
          } @case ('password') {
          {{ 'chatAccess.password.title' | translate }}
          } @case ('private') {
          {{ 'chatAccess.private.title' | translate }}
          } @case ('error') {
          {{ 'chatAccess.error.title' | translate }}
          } @case ('empty') {
          {{ 'chatAccess.empty.title' | translate }}
          } }
        </h2>


        <p class="dialog-description">
          @switch (dialogType()) { @case ('loading') {
          {{ 'chatAccess.loading.description' | translate }}
          } @case ('processing') {
          {{ 'chatAccess.processing.description' | translate }}
          } @case ('disabled') {
          {{ 'chatAccess.disabled.description' | translate }}
          } @case ('password') {
          {{ 'chatAccess.password.description' | translate }}
          } @case ('private') {
          {{ 'chatAccess.private.description' | translate }}
          } @case ('error') {
          {{ (errorMessage() || 'chatAccess.error.description') | translate }}
          } @case ('empty') {
          {{ (canEdit() ? 'chatAccess.empty.ownerDescription' : 'chatAccess.empty.description') | translate }}
          } }
        </p>

        @if (dialogType() === 'password') {
        <div class="password-form">
          @if (passwordError()) {
          <div class="password-error" role="alert">
            <span class="password-error-icon" aria-hidden="true"></span>
            <span>{{ passwordError() | translate }}</span>
          </div>
          }
          <div class="form-group">
            <label class="form-label required" for="chat-access-password">
              {{ 'chatAccess.password.label' | translate }}
            </label>
            <input
              #passwordInput
              id="chat-access-password"
              type="password"
              class="form-input"
              [(ngModel)]="passwordValue"
              (keyup.enter)="onSubmitPassword()"
              [placeholder]="'chatAccess.password.placeholder' | translate"
              [disabled]="isSubmitting()"
            />
          </div>
        </div>
        }

        <!-- only the states with a button render the actions row, so the
             others do not keep its spacing -->
        @switch (dialogType()) { @case ('password') {
        <div class="dialog-actions">
          <button
            class="btn btn-primary"
            (click)="onSubmitPassword()"
            [disabled]="!passwordValue().trim() || isSubmitting()"
          >
            @if (isSubmitting()) {
            <div class="loading-spinner small"></div>
            {{ 'chatAccess.actions.checking' | translate }}
            } @else {
            {{ 'chatAccess.actions.submit' | translate }}
            }
          </button>
        </div>
        } @case ('private') {
        <div class="dialog-actions">
          <button class="btn btn-primary" (click)="onLogin()">
            {{ 'chatAccess.actions.login' | translate }}
          </button>
        </div>
        } @case ('empty') { @if (canEdit()) {
        <div class="dialog-actions">
          <button class="btn btn-primary" (click)="addSources.emit()">
            {{ 'chatAccess.actions.addSources' | translate }}
          </button>
        </div>
        } } }
      </div>
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChatAccessDialogComponent {
  dialogType = input.required<AccessDialogType>();
  errorMessage = input<string | null>(null);
  passwordError = input<string | null>(null);
  isSubmitting = input<boolean>(false);
  // The viewer owns the chatbot: the empty state offers to add sources.
  canEdit = input<boolean>(false);

  submitPassword = output<string>();
  cancelled = output<void>();
  login = output<void>();
  addSources = output<void>();

  passwordValue = signal('');

  private passwordInput = viewChild<ElementRef<HTMLInputElement>>('passwordInput');

  constructor() {
    // focus the password field when it appears, so typing (and Enter to
    // submit) works immediately; the autofocus attribute is disallowed by
    // the template accessibility lint rules
    effect(() => {
      this.passwordInput()?.nativeElement.focus();
    });
  }

  onSubmitPassword(): void {
    const password = this.passwordValue().trim();
    if (password && !this.isSubmitting()) {
      this.submitPassword.emit(password);
    }
  }

  onCancel(): void {
    this.passwordValue.set('');
    this.cancelled.emit();
  }

  onLogin(): void {
    this.login.emit();
  }
}
