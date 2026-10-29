import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { TranslatePipe } from '@ngx-translate/core';
import { ChatbotService } from '../../../../services/chatbot/chatbot.service';
import { SessionService } from '../../../../services/sessions/session.service';
import { SupervisedSessionDetail } from '../../../../interfaces/session-i';
import {
  WelcomeDraft,
  sessionWelcomeFrom,
  welcomeDraftFrom,
  welcomeDraftIsValid,
} from '../session-format';
import { LocalizedSuggestions, LocalizedText } from '../../../../core/interface-language';
import { SessionWelcomeFormComponent } from '../session-welcome-form/session-welcome-form.component';
import { ModalDialogDirective } from '../../../../core/modal-dialog.directive';

// "Réglages" on the live dashboard: the same welcome form as the wizard's,
// saved while the session runs. Open rooms get the new suggestions at once;
// the opening question applies to rooms entered from now on.
@Component({
  selector: 'app-session-settings-dialog',
  imports: [TranslatePipe, SessionWelcomeFormComponent, ModalDialogDirective],
  template: `
    <dialog appModalDialog class="modal-container session-settings-modal" aria-labelledby="session-settings-title" (dismissed)="closed.emit()">
      <div class="modal-header">
        <h2 id="session-settings-title">{{ 'sessions.settings.title' | translate }}</h2>
        <button type="button" class="close-button" [attr.aria-label]="'sessions.links.close' | translate" (click)="closed.emit()">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" /></svg>
        </button>
      </div>
      <div class="modal-content">
        <p class="session-settings-intro">{{ 'sessions.settings.intro' | translate }}</p>
        @if (chatbot.error()) {
        <p class="form-error" role="alert">{{ 'sessions.errors.chatbotLoadFailed' | translate }}</p>
        }
        @if (draft(); as current) {
        <app-session-welcome-form
          [chatbotName]="session().chatbot_name"
          [chatbotSuggestions]="chatbotSuggestions()"
          [chatbotOpeningQuestion]="chatbotOpeningQuestion()"
          [draft]="current"
          (draftChange)="draft.set($event)"
        />
        }
        @if (error()) {
        <p class="form-error" role="alert">{{ error() | translate }}</p>
        }
      </div>
      <div class="modal-footer">
        <button type="button" class="btn btn-secondary" (click)="closed.emit()">{{ 'sessions.create.cancel' | translate }}</button>
        <button type="button" class="btn btn-primary" [disabled]="!canSave()" (click)="save()">
          {{ (saving() ? 'sessions.settings.saving' : 'sessions.settings.save') | translate }}
        </button>
      </div>
    </dialog>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SessionSettingsDialogComponent implements OnInit {
  private chatbotService = inject(ChatbotService);
  private sessionService = inject(SessionService);

  session = input.required<SupervisedSessionDetail>();
  saved = output<SupervisedSessionDetail>();
  closed = output<void>();

  // Taken once on open: live events replace the session object, and must not
  // reset what the teacher is typing.
  draft = signal<WelcomeDraft | null>(null);
  saving = signal(false);
  error = signal<string | null>(null);
  canSave = computed(() => {
    const draft = this.draft();
    return draft !== null && welcomeDraftIsValid(draft) && !this.saving();
  });

  // A deleted chatbot has nothing to offer: its options show as empty.
  chatbot = rxResource({
    params: () => this.session().chatbot_id ?? undefined,
    stream: ({ params }) => this.chatbotService.getChatbotById(params),
  });
  chatbotSuggestions = computed<LocalizedSuggestions>(() => (this.chatbot.hasValue() ? this.chatbot.value().prompt_suggestions : {}));
  chatbotOpeningQuestion = computed<LocalizedText>(() => (this.chatbot.hasValue() ? this.chatbot.value().opening_question : {}));

  ngOnInit(): void {
    this.draft.set(welcomeDraftFrom(this.session().welcome));
  }

  save(): void {
    const draft = this.draft();
    if (draft === null || !this.canSave()) return;
    this.saving.set(true);
    this.error.set(null);
    this.sessionService.updateWelcome(this.session().id, sessionWelcomeFrom(draft)).subscribe({
      next: (session) => {
        this.saving.set(false);
        this.saved.emit(session);
      },
      error: (err) => {
        console.error('Error saving session settings:', err);
        this.saving.set(false);
        this.error.set('sessions.errors.actionFailed');
      },
    });
  }
}
