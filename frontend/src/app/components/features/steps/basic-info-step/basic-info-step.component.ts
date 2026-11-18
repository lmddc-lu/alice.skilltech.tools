import {
  Component,
  computed,
  input,
  output,
  inject,
  OnInit,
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
            [class.is-invalid]="nameMissing()"
            [attr.aria-invalid]="nameMissing() || null"
            aria-describedby="basic-info-name-count"
            formControlName="name"
            [placeholder]="'newChatbot.basicInfo.namePlaceholder' | translate"
            [maxlength]="nameMax"
          />
          <!-- what is missing on the left, the count on the right -->
          <div class="field-foot">
            @if (nameMissing()) {
            <span class="form-error" role="alert">
              {{ 'newChatbot.basicInfo.nameRequired' | translate }}
            </span>
            }
            <span class="field-count" id="basic-info-name-count">{{ data().name.length }} / {{ nameMax }}</span>
          </div>
        </div>
        <div class="form-group">
          <label class="form-label" for="basic-info-description">
            {{ 'newChatbot.basicInfo.descriptionOptional' | translate }}
          </label>
          <textarea
            id="basic-info-description"
            type="text"
            class="form-control"
            formControlName="description"
            [maxlength]="descriptionMax"
            rows="5"
            aria-describedby="basic-info-description-count"
            [placeholder]="'newChatbot.basicInfo.descriptionPlaceholder' | translate"
          >
          </textarea>
          <div class="field-foot">
            <span class="field-count" id="basic-info-description-count">{{ data().description.length }} / {{ descriptionMax }}</span>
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
  // set by the wizard once Next was clicked with the name missing
  showErrors = input(false);

  readonly nameMax = 100;
  readonly descriptionMax = 500;
  nameMissing = computed(() => this.showErrors() && !this.data().name.trim());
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
