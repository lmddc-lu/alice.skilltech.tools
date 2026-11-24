import { ChangeDetectionStrategy, Component, computed, input, linkedSignal, model, signal, untracked } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import {
  MAX_PROMPT_SUGGESTIONS,
  OPENING_QUESTION_MAX_CHARS,
  PROMPT_SUGGESTION_MAX_CHARS,
} from '../../../../core/chat-limits';
import {
  INTERFACE_LANGUAGES,
  LocalizedSuggestions,
  LocalizedText,
  compactSuggestions,
  compactText,
  injectInterfaceLanguage,
  sameInEveryLanguage,
  setInLanguages,
} from '../../../../core/interface-language';
import { LanguageTabsComponent } from '../../../shared/components/language-tabs/language-tabs.component';
import { WelcomeDraft, shownOpeningQuestion, shownSuggestions } from '../session-format';

const sameList = (a: readonly string[], b: readonly string[]) => a.length === b.length && a.every((s, i) => s === b[i]);
const sameText = (a: LocalizedText, b: LocalizedText) => {
  const [ca, cb] = [compactText(a), compactText(b)];
  return INTERFACE_LANGUAGES.every((lang) => ca[lang] === cb[lang]);
};
const sameSuggestions = (a: LocalizedSuggestions, b: LocalizedSuggestions) => {
  const [ca, cb] = [compactSuggestions(a), compactSuggestions(b)];
  return INTERFACE_LANGUAGES.every((lang) => sameList(ca[lang] ?? [], cb[lang] ?? []));
};

// What students see on entering their room, built like the chatbot page: the
// opening question and the prompt suggestions as they will appear, each with a
// pencil to change them for this session. One text goes to every language,
// or language tabs pick the version shown and changed; students see the one
// of their interface language.
// Changes start from what is shown (the chatbot's by default); "Restore" goes
// back to the chatbot's for the selected language. Edits go straight into the
// draft; Cancel puts back what was there before. Shared by the creation wizard
// and the dashboard settings dialog.
@Component({
  selector: 'app-session-welcome-form',
  imports: [TranslatePipe, LanguageTabsComponent],
  template: `
    @let d = draft();
    @let lang = language();
    <app-language-tabs
      [(language)]="language"
      [filled]="filled()"
      [disabled]="false"
      [sameForAll]="sameForAll()"
      (sameForAllChange)="setSameForAll($event)"
      [uniform]="uniform()"
      [modeLocked]="editingOpening() || editingSuggestions()"
    >
      <ng-template #languagePanel>
        <!-- opening question first: it is what the student sees first -->
        <section class="welcome-section">
          <div class="welcome-header">
            <h3>{{ 'sessions.welcome.opening.title' | translate }}</h3>
            <span class="info-tooltip" tabindex="0" [attr.aria-label]="'sessions.welcome.opening.hint' | translate">
              <img src="/icons/info.svg" alt="" width="14" height="14" />
              <span class="tooltip-text" aria-hidden="true">{{ 'sessions.welcome.opening.hint' | translate }}</span>
            </span>
            @if (openingModified() && !editingOpening()) {
            <span class="welcome-modified">{{ 'sessions.welcome.modified' | translate }}</span>
            }
          </div>

          @if (!editingOpening()) {
          <div class="welcome-display-row">
            @if (openingShown(); as question) {
            <p class="welcome-display-text">{{ question }}</p>
            } @else {
            <p class="welcome-display-text is-empty">{{ 'sessions.welcome.opening.empty' | translate }}</p>
            }
            <button type="button" class="btn-icon" [attr.aria-label]="'sessions.welcome.opening.edit' | translate" [title]="'sessions.welcome.opening.edit' | translate" (click)="startOpening()">
              <img src="/icons/edit.svg" alt="" width="16" height="16" />
            </button>
          </div>
          <!-- quiet links: show nothing, or go back to the chatbot's -->
          <div class="welcome-links">
            @if (openingShown()) {
            <button type="button" class="welcome-reset" (click)="clearOpening()">{{ 'sessions.welcome.opening.clear' | translate }}</button>
            }
            @if (openingModified()) {
            <button type="button" class="welcome-reset" (click)="resetOpening()">{{ 'sessions.welcome.opening.reset' | translate }}</button>
            }
          </div>
          } @else {
          <div class="welcome-edit">
            <textarea
              class="form-textarea"
              rows="2"
              [maxLength]="openingQuestionMaxChars"
              [value]="d.openingQuestion[lang] ?? ''"
              (input)="setOpeningQuestion($any($event.target).value)"
              [placeholder]="'sessions.welcome.opening.placeholder' | translate"
              [attr.aria-label]="'sessions.welcome.opening.title' | translate"
            ></textarea>
            <p class="welcome-edit-hint">{{ 'sessions.welcome.opening.emptyHint' | translate }}</p>
            <div class="welcome-edit-actions">
              <button type="button" class="btn btn-ghost btn-sm" (click)="cancelOpening()">{{ 'sessions.welcome.cancel' | translate }}</button>
              <button type="button" class="btn btn-primary btn-sm" (click)="doneOpening()">{{ 'sessions.welcome.done' | translate }}</button>
            </div>
          </div>
          }
        </section>

        <section class="welcome-section">
          <div class="welcome-header">
            <h3>{{ 'sessions.welcome.suggestions.title' | translate }}</h3>
            <span class="info-tooltip" tabindex="0" [attr.aria-label]="'sessions.welcome.suggestions.hint' | translate">
              <img src="/icons/info.svg" alt="" width="14" height="14" />
              <span class="tooltip-text" aria-hidden="true">{{ 'sessions.welcome.suggestions.hint' | translate }}</span>
            </span>
            @if (suggestionsModified() && !editingSuggestions()) {
            <span class="welcome-modified">{{ 'sessions.welcome.modified' | translate }}</span>
            }
          </div>

          @if (!editingSuggestions()) {
          <div class="welcome-display-row">
            @if (suggestionsShown().length > 0) {
            <ul class="welcome-display-list">
              @for (suggestion of suggestionsShown(); track $index) {
              <li>{{ suggestion }}</li>
              }
            </ul>
            } @else {
            <p class="welcome-display-text is-empty">{{ 'sessions.welcome.suggestions.empty' | translate }}</p>
            }
            <button type="button" class="btn-icon" [attr.aria-label]="'sessions.welcome.suggestions.edit' | translate" [title]="'sessions.welcome.suggestions.edit' | translate" (click)="startSuggestions()">
              <img src="/icons/edit.svg" alt="" width="16" height="16" />
            </button>
          </div>
          <div class="welcome-links">
            @if (suggestionsShown().length > 0) {
            <button type="button" class="welcome-reset" (click)="clearSuggestions()">{{ 'sessions.welcome.suggestions.clear' | translate }}</button>
            }
            @if (suggestionsModified()) {
            <button type="button" class="welcome-reset" (click)="resetSuggestions()">{{ 'sessions.welcome.suggestions.reset' | translate }}</button>
            }
          </div>
          } @else {
          @let editedSuggestions = d.suggestions[lang] ?? [];
          <div class="welcome-edit">
            <ol class="welcome-suggestion-list">
              @for (suggestion of editedSuggestions; track $index) {
              <li class="welcome-suggestion-row">
                <input
                  class="form-input"
                  type="text"
                  [maxLength]="suggestionMaxChars"
                  [value]="suggestion"
                  (input)="updateSuggestion($index, $any($event.target).value)"
                  [placeholder]="'sessions.welcome.suggestions.placeholder' | translate"
                  [attr.aria-label]="'sessions.welcome.suggestions.item' | translate : { n: $index + 1 }"
                />
                <button
                  class="btn-icon"
                  type="button"
                  (click)="removeSuggestion($index)"
                  [attr.aria-label]="'sessions.welcome.suggestions.remove' | translate : { n: $index + 1 }"
                  [title]="'sessions.welcome.suggestions.remove' | translate : { n: $index + 1 }"
                >
                  <img src="/icons/trash.svg" alt="" width="16" height="16" aria-hidden="true" />
                </button>
              </li>
              }
            </ol>
            <div class="welcome-suggestion-footer">
              @if (editedSuggestions.length < maxSuggestions) {
              <button class="btn btn-ghost btn-sm" type="button" (click)="addSuggestion()">
                {{ 'sessions.welcome.suggestions.add' | translate }}
                <img src="/icons/plus.svg" alt="" width="16" height="16" aria-hidden="true" />
              </button>
              }
              <span class="welcome-count">{{ editedSuggestions.length }} / {{ maxSuggestions }}</span>
            </div>
            <div class="welcome-edit-actions">
              <button type="button" class="btn btn-ghost btn-sm" (click)="cancelSuggestions()">{{ 'sessions.welcome.cancel' | translate }}</button>
              <button type="button" class="btn btn-primary btn-sm" (click)="doneSuggestions()">{{ 'sessions.welcome.done' | translate }}</button>
            </div>
          </div>
          }
        </section>
      </ng-template>
    </app-language-tabs>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SessionWelcomeFormComponent {
  // Empty when the chatbot has none or was deleted since the session started.
  chatbotName = input.required<string>();
  chatbotSuggestions = input.required<LocalizedSuggestions>();
  chatbotOpeningQuestion = input.required<LocalizedText>();
  draft = model.required<WelcomeDraft>();

  readonly maxSuggestions = MAX_PROMPT_SUGGESTIONS;
  readonly suggestionMaxChars = PROMPT_SUGGESTION_MAX_CHARS;
  readonly openingQuestionMaxChars = OPENING_QUESTION_MAX_CHARS;

  // the version shown and changed; starts on the teacher's own language
  language = signal(injectInterfaceLanguage()());

  editingOpening = signal(false);
  editingSuggestions = signal(false);
  // the draft as it was when editing started, for Cancel
  private openingBefore: WelcomeDraft | null = null;
  private suggestionsBefore: WelcomeDraft | null = null;

  // what the students will see, in every language and in the selected one
  private openingAll = computed(() => shownOpeningQuestion(this.draft(), this.chatbotOpeningQuestion()));
  private suggestionsAll = computed(() => shownSuggestions(this.draft(), this.chatbotSuggestions()));
  openingShown = computed(() => this.openingAll()[this.language()] ?? null);
  suggestionsShown = computed(() => this.suggestionsAll()[this.language()] ?? []);

  filled = computed(() =>
    INTERFACE_LANGUAGES.filter((lang) => !!this.openingAll()[lang] || (this.suggestionsAll()[lang]?.length ?? 0) > 0)
  );
  uniform = computed(() => sameInEveryLanguage(this.openingAll(), this.suggestionsAll()));
  // One text for every language when what is shown is the same everywhere.
  // Set again when the chatbot's texts arrive, not on every edit.
  sameForAll = linkedSignal({
    source: () => [this.chatbotOpeningQuestion(), this.chatbotSuggestions()],
    computation: () => untracked(() => this.uniform()),
  });
  // the languages an edit is written to
  private editedLanguages = computed(() => (this.sameForAll() ? INTERFACE_LANGUAGES : [this.language()]));

  // One text for every language starts from the selected language's texts.
  setSameForAll(sameForAll: boolean): void {
    if (sameForAll) {
      const [question, suggestions] = [this.openingShown() ?? '', this.suggestionsShown()];
      this.settleOpening(setInLanguages({}, INTERFACE_LANGUAGES, question));
      this.settleSuggestions(setInLanguages({}, INTERFACE_LANGUAGES, suggestions));
    }
    this.sameForAll.set(sameForAll);
  }

  // the selected language differs from the chatbot's
  openingModified = computed(
    () => this.draft().openingSource !== 'chatbot' && (this.openingShown() ?? '') !== (this.chatbotOpeningQuestion()[this.language()] ?? '')
  );
  suggestionsModified = computed(
    () => this.draft().suggestionSource !== 'chatbot' && !sameList(this.suggestionsShown(), this.chatbotSuggestions()[this.language()] ?? [])
  );

  // Editing starts from what is shown: the chatbot's questions become the
  // session's own, ready to be adjusted.
  startOpening(): void {
    const d = this.draft();
    this.openingBefore = d;
    this.draft.set({ ...d, openingSource: 'session', openingQuestion: { ...this.openingAll() } });
    this.editingOpening.set(true);
  }

  setOpeningQuestion(value: string): void {
    const d = this.draft();
    this.draft.set({ ...d, openingSource: 'session', openingQuestion: setInLanguages(d.openingQuestion, this.editedLanguages(), value) });
  }

  doneOpening(): void {
    this.settleOpening(this.draft().openingQuestion);
    this.editingOpening.set(false);
  }

  cancelOpening(): void {
    if (this.openingBefore) this.draft.set({ ...this.draft(), openingSource: this.openingBefore.openingSource, openingQuestion: this.openingBefore.openingQuestion });
    this.editingOpening.set(false);
  }

  // no opening question in the edited languages: those students write first
  clearOpening(): void {
    this.settleOpening(setInLanguages(this.openingAll(), this.editedLanguages(), ''));
  }

  resetOpening(): void {
    const chatbots = this.chatbotOpeningQuestion()[this.language()] ?? '';
    this.settleOpening(setInLanguages(this.openingAll(), this.editedLanguages(), chatbots));
  }

  // No question in any language: none. Same as the chatbot's: back to
  // following it. Otherwise the session's own.
  private settleOpening(own: LocalizedText): void {
    const questions = compactText(own);
    const source = Object.keys(questions).length === 0 ? 'none' : sameText(questions, this.chatbotOpeningQuestion()) ? 'chatbot' : 'session';
    this.draft.set({ ...this.draft(), openingSource: source, openingQuestion: questions });
  }

  startSuggestions(): void {
    const d = this.draft();
    this.suggestionsBefore = d;
    const shown = this.suggestionsShown();
    const own = setInLanguages(this.suggestionsAll(), this.editedLanguages(), shown.length ? [...shown] : ['']);
    this.draft.set({ ...d, suggestionSource: 'session', suggestions: own });
    this.editingSuggestions.set(true);
  }

  private setEditedSuggestions(list: string[]): void {
    const d = this.draft();
    this.draft.set({ ...d, suggestions: setInLanguages(d.suggestions, this.editedLanguages(), list) });
  }

  private editedSuggestions(): string[] {
    return this.draft().suggestions[this.language()] ?? [];
  }

  updateSuggestion(index: number, value: string): void {
    this.setEditedSuggestions(this.editedSuggestions().map((s, i) => (i === index ? value : s)));
  }

  addSuggestion(): void {
    this.setEditedSuggestions([...this.editedSuggestions(), '']);
  }

  removeSuggestion(index: number): void {
    this.setEditedSuggestions(this.editedSuggestions().filter((_, i) => i !== index));
  }

  doneSuggestions(): void {
    this.settleSuggestions(this.draft().suggestions);
    this.editingSuggestions.set(false);
  }

  cancelSuggestions(): void {
    if (this.suggestionsBefore) this.draft.set({ ...this.draft(), suggestionSource: this.suggestionsBefore.suggestionSource, suggestions: this.suggestionsBefore.suggestions });
    this.editingSuggestions.set(false);
  }

  // no suggestions in the edited languages for this session
  clearSuggestions(): void {
    this.settleSuggestions(setInLanguages(this.suggestionsAll(), this.editedLanguages(), []));
  }

  resetSuggestions(): void {
    const chatbots = this.chatbotSuggestions()[this.language()] ?? [];
    this.settleSuggestions(setInLanguages(this.suggestionsAll(), this.editedLanguages(), chatbots));
  }

  // Blank rows and languages go; the chatbot's lists unchanged means
  // following the chatbot.
  private settleSuggestions(own: LocalizedSuggestions): void {
    const suggestions = compactSuggestions(own);
    const source = sameSuggestions(suggestions, this.chatbotSuggestions()) ? 'chatbot' : 'session';
    this.draft.set({ ...this.draft(), suggestionSource: source, suggestions });
  }
}
