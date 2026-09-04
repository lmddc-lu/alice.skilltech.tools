import {
  Component,
  input,
  output,
  signal,
  inject,
  OnInit,
  computed,
  effect,
  ChangeDetectionStrategy,
} from '@angular/core';

import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import { WizardData } from '../../new-chatbot/new-chatbot.component';

@Component({
  selector: 'app-basic-info-step',
  template: `
    <div class="step-container">
      <form [formGroup]="form" class="wizard-form">
        <div class="form-group">
          <label class="form-label required" for="basic-info-name">
            {{ 'newChatbot.basicInfo.name' | translate }}
          </label>
          <input
            id="basic-info-name"
            type="text"
            class="form-control"
            formControlName="name"
            [placeholder]="'newChatbot.basicInfo.namePlaceholder' | translate"
            maxlength="100"
          />
          @if (form.get('name')?.invalid && form.get('name')?.touched) {
          <span class="form-error">
            {{ 'newChatbot.basicInfo.nameRequired' | translate }}
          </span>
          }
        </div>
        <div class="form-group">
          <label class="form-label" for="basic-info-description">
            Description
          </label>
          <textarea
            id="basic-info-description"
            type="text"
            class="form-control"
            formControlName="description"
            maxlength="300"
            rows="5"
            [placeholder]="'newChatbot.basicInfo.descriptionPlaceholder' | translate"
          >
          </textarea>
        </div>

        @if (isMoodleFlow()) {
        <div class="form-group">
          <label class="form-label required" for="basic-info-moodle-url">
            {{ 'newChatbot.basicInfo.moodleUrl' | translate }}
          </label>
          <input
            id="basic-info-moodle-url"
            type="url"
            class="form-control"
            formControlName="moodleUrl"
            [placeholder]="
              'newChatbot.basicInfo.moodleUrlPlaceholder' | translate
            "
          />
          @if (form.get('moodleUrl')?.invalid && form.get('moodleUrl')?.touched)
          {
          <span class="form-error">
            {{ 'newChatbot.basicInfo.moodleUrlRequired' | translate }}
          </span>
          }
        </div>

        <div class="form-group">
          <label class="form-label required" for="basic-info-moodle-token">
            {{ 'newChatbot.basicInfo.moodleToken' | translate }}
          </label>
          <div class="input-with-action">
            <input
              id="basic-info-moodle-token"
              [type]="showToken() ? 'text' : 'password'"
              class="form-control"
              formControlName="moodleToken"
              [placeholder]="
                'newChatbot.basicInfo.moodleTokenPlaceholder' | translate
              "
            />
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              (click)="toggleTokenVisibility()"
            >
              <img
                [src]="showToken() ? '/icons/eye-off.svg' : '/icons/eye.svg'"
                [alt]="showToken() ? 'Hide' : 'Show'"
                width="16"
                height="16"
              />
            </button>
          </div>
          @if (form.get('moodleToken')?.invalid &&
          form.get('moodleToken')?.touched) {
          <span class="form-error">
            {{ 'newChatbot.basicInfo.moodleTokenRequired' | translate }}
          </span>
          }
        </div>

        <div class="form-group">
          <div class="connection-status">
            @if (isVerifying()) {
            <div class="status-message verifying">
              <div class="loading-spinner small"></div>
              {{ 'newChatbot.basicInfo.verifying' | translate }}
            </div>
            } @else if (connectionStatus() === 'success') {
            <div class="status-message success">
              <img
                src="/icons/icon_check3.svg"
                alt="Success"
                width="16"
                height="16"
              />
              <div>
                {{ 'newChatbot.basicInfo.connectionSuccess' | translate }}
              </div>
            </div>
            } @else if (connectionStatus() === 'error') {
            <div class="status-message error">
              <img
                src="/icons/icon_cross.svg"
                alt="Error"
                width="16"
                height="16"
              />
              {{
                connectionError() ||
                  ('newChatbot.basicInfo.connectionError' | translate)
              }}
            </div>
            }

            <button
              type="button"
              class="btn btn-primary"
              (click)="verifyConnection()"
              [disabled]="!canVerify() || isVerifying()"
            >
              <img
                src="/icons/refresh.svg"
                alt="Verify"
                width="16"
                height="16"
              />
              {{ 'newChatbot.basicInfo.verifyConnection' | translate }}
            </button>
          </div>
        </div>
      </form>
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ReactiveFormsModule, TranslatePipe],
})
export class BasicInfoStepComponent implements OnInit {
  private fb = inject(FormBuilder);

  data = input.required<WizardData>();
  dataChange = output<Partial<WizardData>>();

  form = this.fb.group({
    name: ['', [Validators.required, Validators.minLength(3)]],
    description: [''],
  });

  ngOnInit(): void {
    const currentData = this.data();
    this.form.patchValue(
      { name: currentData.name, description: currentData.description },
      { emitEvent: false }
    );

    this.form.valueChanges.subscribe((values) => {
      this.dataChange.emit({
        name: values.name || '',
        description: values.description || '',
      });
    });
  }
}
