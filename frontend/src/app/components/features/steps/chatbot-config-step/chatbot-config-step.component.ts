import {
  Component,
  computed,
  input,
  output,
  signal,
  ChangeDetectionStrategy,
} from '@angular/core';

import { FormsModule } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import { WizardData } from '../../new-chatbot/new-chatbot.component';

@Component({
  selector: 'app-chatbot-config-step',
  template: `
    <div class="step-container personality">
      <div class="config-form">
        <div class="config-section">
          <h3 class="section-title">
            {{ 'newChatbot.config.chatbotTypeTitle' | translate }}
          </h3>
          <p class="section-description">
            {{ 'newChatbot.config.chatbotTypeDescription' | translate }}
          </p>

          <!-- same cards as the chatbot page: two rows of two -->
          <div class="persona-cards">
            @for (card of personaOptions; track card.id) {
            <div
              class="persona-card"
              role="button"
              tabindex="0"
              [class.selected]="data().chatbotType === card.id"
              [attr.aria-pressed]="data().chatbotType === card.id"
              (click)="updateChatbotType(card.id)"
              (keydown.enter)="updateChatbotType(card.id)"
              (keydown.space)="$event.preventDefault(); updateChatbotType(card.id)"
            >
              <div class="infos">
                <h4>{{ card.titleKey | translate }}</h4>
                <p [innerHTML]="card.descriptionKey | translate"></p>
              </div>
              <img [src]="card.avatar" alt="" />
            </div>
            }
          </div>

          @if (data().chatbotType === 'custom') {
          <!-- same as the chatbot page: the prompt, then the guide -->
          <div class="custom-persona-section">
            <textarea
              id="custom-persona"
              class="form-textarea"
              [ngModel]="data().customPersona"
              (ngModelChange)="updateCustomPersona($event)"
              [placeholder]="'editChatbot.personaCustomPlaceholder' | translate"
              [attr.aria-label]="'editChatbot.personaCustom' | translate"
              rows="6"
              maxlength="5000"
            ></textarea>
            <a
              class="doc-link"
              href="https://documentation.skilltech.tools/platform/alice.skilltech.tools/guides/custom-persona/"
              target="_blank"
              rel="noopener noreferrer"
            >
              {{ 'editChatbot.personaCustomLearnMore' | translate }}
              <img src="/icons/external-link.svg" alt="" width="14" height="14" />
            </a>
          </div>
          }
        </div>

        <div class="config-section">
          <div class="section-title-row">
            <h3 class="section-title">
              {{ 'editChatbot.promptSuggestions' | translate }}
            </h3>
            <span class="info-tooltip">
              <img src="/icons/info.svg" alt="Info" width="14" height="14" />
              <span class="tooltip-text">{{ 'editChatbot.promptSuggestionsDescription' | translate }}</span>
            </span>
          </div>

          <div class="suggestions-edit-list">
            @for (suggestion of data().promptSuggestions; track $index) {
            <div class="suggestion-edit-row">
              <input
                type="text"
                class="form-input"
                [value]="suggestion"
                (input)="updateSuggestion($index, $any($event.target).value)"
                [placeholder]="'editChatbot.suggestionPlaceholder' | translate"
                maxlength="150"
              />
              <button
                class="btn-icon btn-remove"
                (click)="removeSuggestion($index)"
                title="Remove"
              >
                <img
                  src="/icons/x-circle.svg"
                  alt="Remove"
                  width="16"
                  height="16"
                />
              </button>
            </div>
            }
          </div>
          @if (data().promptSuggestions.length < 4) {
          <button class="btn btn-ghost btn-sm" (click)="addSuggestion()">
            + {{ 'editChatbot.addSuggestion' | translate }}
          </button>
          } @else {
          <span class="field-hint">{{ 'editChatbot.maxSuggestions' | translate }}</span>
          }
        </div>

        <div class="config-section">
          <label class="toggle-row">
            <input
              type="checkbox"
              class="st2"
              [ngModel]="data().citeSources"
              (ngModelChange)="updateCiteSources($event)"
            />
            <span class="toggle-label">
              {{ 'newChatbot.config.citeSources' | translate }}
            </span>
            <span class="info-tooltip">
              <img src="/icons/info.svg" alt="Info" width="14" height="14" />
              <span class="tooltip-text">{{ 'newChatbot.config.citeSourcesDescription' | translate }}</span>
            </span>
          </label>
        </div>

        @let lang = language();
        <app-language-tabs
          [(language)]="language"
          [filled]="filled()"
          [disabled]="false"
          [sameForAll]="data().welcomeSameForAll"
          (sameForAllChange)="updateSameForAll($event)"
          [uniform]="uniform()"
          [modeLocked]="false"
        >
          <ng-template #languagePanel>
            <div class="config-section">
              <div class="section-title-row">
                <h3 class="section-title">
                  {{ 'editChatbot.openingQuestionOptional' | translate }}
                </h3>
                <span class="info-tooltip">
                  <img src="/icons/info.svg" alt="Info" width="14" height="14" />
                  <span class="tooltip-text">{{ 'editChatbot.openingQuestionDescription' | translate }}</span>
                </span>
              </div>
              <textarea
                class="form-textarea"
                [ngModel]="data().openingQuestion[lang] ?? ''"
                (ngModelChange)="updateOpeningQuestion($event)"
                [placeholder]="'editChatbot.openingQuestionPlaceholder' | translate"
                rows="2"
                [maxlength]="openingQuestionMaxChars"
              ></textarea>
            </div>

            <div class="config-section">
              <div class="section-title-row">
                <h3 class="section-title">
                  {{ 'editChatbot.promptSuggestionsOptional' | translate }}
                </h3>
                <span class="info-tooltip">
                  <img src="/icons/info.svg" alt="Info" width="14" height="14" />
                  <span class="tooltip-text">{{ 'editChatbot.promptSuggestionsDescription' | translate }}</span>
                </span>
              </div>

              @let suggestions = data().promptSuggestions[lang] ?? [];
              <div class="suggestions-edit-list">
                @for (suggestion of suggestions; track $index) {
                <div class="suggestion-edit-row">
                  <input
                    type="text"
                    class="form-input"
                    [value]="suggestion"
                    (input)="updateSuggestion($index, $any($event.target).value)"
                    [placeholder]="'editChatbot.suggestionPlaceholder' | translate"
                    maxlength="150"
                  />
                  <button
                    class="btn-icon btn-remove"
                    (click)="removeSuggestion($index)"
                    title="Remove"
                  >
                    <img
                      src="/icons/x-circle.svg"
                      alt="Remove"
                      width="16"
                      height="16"
                    />
                  </button>
                </div>
                }
              </div>
              @if (suggestions.length < maxPromptSuggestions) {
              <button type="button" class="btn btn-ghost btn-sm add-suggestion" (click)="addSuggestion()">
                {{ 'editChatbot.addSuggestion' | translate }}
                <img src="/icons/plus.svg" alt="" width="16" height="16" aria-hidden="true" />
              </button>
              } @else {
              <span class="field-hint">{{ 'editChatbot.maxSuggestions' | translate: { max: maxPromptSuggestions } }}</span>
              }
            </div>
          </ng-template>
        </app-language-tabs>
      </div>
    </div>
  `,
  styleUrl: './chatbot-config-step.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, TranslatePipe, LanguageTabsComponent],
})
export class ChatbotConfigStepComponent {
  readonly personaOptions: { id: WizardData['chatbotType']; titleKey: string; descriptionKey: string; avatar: string }[] = [
    { id: 'assistant', titleKey: 'editChatbot.personaAssistant', descriptionKey: 'editChatbot.personaAssistantDescription', avatar: personaAvatarUrl('assistant') },
    { id: 'teacher', titleKey: 'editChatbot.personaTeacher', descriptionKey: 'editChatbot.personaTeacherDescription', avatar: personaAvatarUrl('teacher') },
    { id: 'studycompanion', titleKey: 'editChatbot.personaStudyCompanion', descriptionKey: 'editChatbot.personaStudyCompanionDescription', avatar: personaAvatarUrl('studycompanion') },
    { id: 'custom', titleKey: 'editChatbot.personaCustom', descriptionKey: 'editChatbot.personaCustomDescription', avatar: personaAvatarUrl('custom') },
  ];

  readonly personaMaxChars = PERSONA_MAX_CHARS;
  readonly maxPromptSuggestions = MAX_PROMPT_SUGGESTIONS;
  readonly openingQuestionMaxChars = OPENING_QUESTION_MAX_CHARS;

  data = input.required<WizardData>();
  dataChange = output<Partial<WizardData>>();

  // the version of the welcome texts shown and edited
  language = signal(injectInterfaceLanguage()());
  filled = computed(() =>
    INTERFACE_LANGUAGES.filter(
      (lang) => !!this.data().openingQuestion[lang]?.trim() || (this.data().promptSuggestions[lang] ?? []).some((s) => s.trim())
    )
  );
  uniform = computed(() => sameInEveryLanguage(this.data().openingQuestion, this.data().promptSuggestions));
  // the languages an edit is written to
  private editedLanguages = computed(() => (this.data().welcomeSameForAll ? INTERFACE_LANGUAGES : [this.language()]));

  updateChatbotType(chatbotType: 'assistant' | 'teacher' | 'studycompanion' | 'custom'): void {
    this.dataChange.emit({ chatbotType });
  }

  updateCustomPersona(customPersona: string): void {
    this.dataChange.emit({ customPersona });
  }

  updateOpeningQuestion(value: string): void {
    this.dataChange.emit({ openingQuestion: setInLanguages(this.data().openingQuestion, this.editedLanguages(), value) });
  }

  // One text for every language starts from the selected language's texts.
  updateSameForAll(sameForAll: boolean): void {
    if (!sameForAll) {
      this.dataChange.emit({ welcomeSameForAll: false });
      return;
    }
    const lang = this.language();
    this.dataChange.emit({
      welcomeSameForAll: true,
      openingQuestion: setInLanguages({}, INTERFACE_LANGUAGES, this.data().openingQuestion[lang] ?? ''),
      promptSuggestions: setInLanguages({}, INTERFACE_LANGUAGES, this.data().promptSuggestions[lang] ?? []),
    });
  }

  updateCiteSources(citeSources: boolean): void {
    this.dataChange.emit({ citeSources });
  }

  private currentSuggestions(): string[] {
    return this.data().promptSuggestions[this.language()] ?? [];
  }

  private emitSuggestions(list: string[]): void {
    this.dataChange.emit({ promptSuggestions: setInLanguages(this.data().promptSuggestions, this.editedLanguages(), list) });
  }

  addSuggestion(): void {
    const current = this.currentSuggestions();
    if (current.length < MAX_PROMPT_SUGGESTIONS) {
      this.emitSuggestions([...current, '']);
    }
  }

  removeSuggestion(index: number): void {
    this.emitSuggestions(this.currentSuggestions().filter((_, i) => i !== index));
  }

  updateSuggestion(index: number, value: string): void {
    this.emitSuggestions(this.currentSuggestions().map((s, i) => (i === index ? value : s)));
  }
}
