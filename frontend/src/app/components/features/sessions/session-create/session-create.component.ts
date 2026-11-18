import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  OnInit,
  afterNextRender,
  computed,
  effect,
  inject,
  signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { rxResource } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { ChatbotService } from '../../../../services/chatbot/chatbot.service';
import { SessionService } from '../../../../services/sessions/session.service';
import { ChatbotI, ChatbotStatus } from '../../../../interfaces/chatbot-i';
import { SessionIdentificationMode, SupervisedSessionCreate } from '../../../../interfaces/session-i';
import {
  INTERFACE_LANGUAGES,
  InterfaceLanguage,
  LocalizedSuggestions,
  LocalizedText,
  compactSuggestions,
  compactText,
  injectInterfaceLanguage,
  languageEntries,
} from '../../../../core/interface-language';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';
import { PluralKeyPipe } from '../../../../core/plural-key.pipe';
import { personaAvatarUrl } from '../../../../core/persona-avatar';
import { nowSignal } from '../../../../core/clock';
import { MAX_ROOMS, MAX_SESSION_HOURS } from '../sessions.constants';
import {
  CHATBOT_WELCOME,
  WelcomeDraft,
  endsAtIsValid,
  parseRoomNames,
  sessionWelcomeFrom,
  shownOpeningQuestion,
  shownSuggestions,
  toDatetimeLocal,
  welcomeDraftFrom,
  welcomeDraftIsValid,
} from '../session-format';
import { SessionWelcomeFormComponent } from '../session-welcome-form/session-welcome-form.component';

const CHATBOT_PREVIEW = 6;
const DURATION_CHOICES: readonly (number | 'other')[] = [45, 60, 90, 120, 'other'];
const DEFAULT_DURATION = 60;

// "HH:MM" as the next such time: today, or tomorrow if already past.
function endFromClockTime(value: string, now: number): Date | null {
  const match = /^(\d{2}):(\d{2})$/.exec(value);
  if (!match) return null;
  const end = new Date(now);
  end.setHours(Number(match[1]), Number(match[2]), 0, 0);
  if (end.getTime() <= now) end.setDate(end.getDate() + 1);
  return end;
}
const CHATBOTS_POLL_MS = 10_000;

type WizardStepId = 'basics' | 'rooms' | 'welcome' | 'access' | 'review';

interface WizardStep {
  id: WizardStepId;
  icon: string;
}

const WIZARD_STEPS: readonly WizardStep[] = [
  { id: 'basics', icon: '/icons/steps/session-chatbot.svg' },
  { id: 'rooms', icon: '/icons/steps/session-rooms.svg' },
  { id: 'welcome', icon: '/icons/steps/session-welcome.svg' },
  { id: 'access', icon: '/icons/steps/session-schedule.svg' },
  { id: 'review', icon: '/icons/steps/session-review.svg' },
];

// Creates a session and its rooms through a short wizard: chatbot and name,
// rooms, what students see on entering, access and timing, then a review. `?chatbot=<id>` preselects the
// chatbot; `?from=<sessionId>` prefills everything from a past session so a
// teacher can re-run a configuration without rebuilding it.
@Component({
  selector: 'app-session-create',
  imports: [FormsModule, TranslatePipe, PluralKeyPipe, RouterLink, LocalizedDatePipe, SessionWelcomeFormComponent],
  template: `
    <!-- same top bar as the chatbot edit page: back, parent, title -->
    <header class="page-topbar">
      <div class="page-topbar-inner">
        <a class="btn btn-back" [routerLink]="['/sessions']" [attr.aria-label]="'sessions.create.back' | translate">
          <img src="/icons/arrow-left.svg" alt="" width="20" height="20" />
        </a>
        <div class="page-topbar-title">
          <a class="page-topbar-parent" [routerLink]="['/sessions']">{{ 'sessions.tab' | translate }}</a>
          <h1>{{ 'sessions.create.title' | translate }}</h1>
        </div>
      </div>
    </header>
    <div class="page-container session-create">
      <form class="wizard-container session-wizard" (ngSubmit)="isLastStep() ? submit() : nextStep()">
        <div class="wizard-progress">
          <div class="progress-steps">
            @for (step of steps; track step.id; let i = $index) {
            <div
              class="progress-step"
              role="button"
              [attr.tabindex]="i + 1 <= currentStep() ? 0 : -1"
              [class.active]="i + 1 === currentStep()"
              [class.completed]="i + 1 < currentStep()"
              [class.clickable]="i + 1 <= currentStep()"
              (click)="goToStep(i + 1)"
              (keydown.enter)="goToStep(i + 1)"
              (keydown.space)="goToStep(i + 1)"
            >
              <div class="step-indicator">
                @if (i + 1 < currentStep()) {
                <img src="/icons/check.svg" alt="" class="completed" width="20" height="18" />
                } @else {
                <img [src]="step.icon" alt="" width="22" height="22" />
                }
              </div>
              <span class="step-label">{{ 'sessions.create.steps.' + step.id + '.label' | translate }}</span>
            </div>
            }
          </div>
        </div>

        <div class="step-card">
          <div class="step-header">
            <div class="step-indicator-badge">
              <span class="step-number">{{ currentStep() }}</span>
              <span class="total-steps">/ {{ steps.length }}</span>
            </div>
            <div class="step-info">
              <h2 class="step-title">{{ 'sessions.create.steps.' + stepId() + '.label' | translate }}</h2>
              <p class="step-description">
                {{ 'sessions.create.steps.' + stepId() + '.description' | translate : { name: selectedChatbot()?.name } }}
              </p>
            </div>
          </div>

          <div class="step-content">
            <div class="step-container">
              @switch (stepId()) {
              @case ('basics') {
              @if (chatbotsLoading()) {
              <!-- placeholders while the chatbots load -->
              <div class="session-chatbot-grid" aria-busy="true">
                @for (i of [1, 2, 3, 4]; track i) {
                <div class="session-choice session-chatbot-option is-skeleton"><span></span><span></span></div>
                }
              </div>
              } @else if (noChatbots()) {
              <div class="sessions-empty-state">
                <span class="sessions-empty-icon bot" aria-hidden="true"></span>
                <p class="sessions-empty-title">{{ 'sessions.create.noChatbotTitle' | translate }}</p>
                <p class="sessions-empty-text">{{ 'sessions.create.noChatbotText' | translate }}</p>
                <a class="btn btn-primary" [routerLink]="['/chatbots/new']">
                  {{ 'sessions.create.createChatbot' | translate }}
                  <img src="/icons/plus.svg" alt="" width="16" height="16" aria-hidden="true" />
                </a>
              </div>
              } @else {
              <!-- chatbots as cards; past a few, a search and the most recent first -->
              <fieldset class="form-group session-chatbot-picker">
                <legend class="form-label required">{{ 'sessions.create.chatbot' | translate }}</legend>
                @if (attempted() && !selectedChatbot()) {
                <span class="form-error">{{ 'sessions.create.errors.chatbotMissing' | translate }}</span>
                }
                @if (readyChatbots().length === 0) {
                <p class="form-hint">{{ 'sessions.create.chatbotsPreparingHint' | translate }}</p>
                }
                @if (readyChatbots().length > chatbotPreview) {
                <div class="session-chatbot-search">
                  <img src="/icons/search.svg" alt="" width="15" height="15" aria-hidden="true" />
                  <input
                    type="search"
                    [placeholder]="'sessions.create.chatbotSearch' | translate"
                    [attr.aria-label]="'sessions.create.chatbotSearch' | translate"
                    [value]="chatbotQuery()"
                    (input)="chatbotQuery.set($any($event.target).value)"
                    (keydown.enter)="$event.preventDefault()"
                  />
                </div>
                }
                <div class="session-chatbot-grid">
                  @for (cb of visibleChatbots(); track cb.id) {
                  <label class="session-choice session-chatbot-option" [class.is-selected]="chatbotId() === cb.id">
                    <input type="radio" name="chatbot" [value]="cb.id" [checked]="chatbotId() === cb.id" (change)="chatbotId.set(cb.id)" />
                    <img class="session-avatar" [src]="cb.avatar_url ?? personaAvatarUrl(cb.persona_type)" alt="" width="40" height="40" />
                    <span class="session-chatbot-text">
                      <span class="session-chatbot-name">{{ cb.name }}</span>
                      @if (cb.description) {
                      <span class="session-chatbot-desc">{{ cb.description }}</span>
                      }
                    </span>
                    <span class="session-chatbot-check" aria-hidden="true"></span>
                  </label>
                  } @empty {
                  @if (chatbotQuery().trim()) {
                  <p class="form-hint">{{ 'sessions.create.chatbotNoMatch' | translate }}</p>
                  }
                  }
                  <!-- still processing their documents: shown, not choosable -->
                  @if (!chatbotQuery().trim()) {
                  @for (cb of preparingChatbots(); track cb.id) {
                  <div class="session-choice session-chatbot-option is-preparing" aria-disabled="true">
                    <img class="session-avatar" [src]="cb.avatar_url ?? personaAvatarUrl(cb.persona_type)" alt="" width="40" height="40" />
                    <span class="session-chatbot-text">
                      <span class="session-chatbot-name">{{ cb.name }}</span>
                      <span class="session-chatbot-desc">{{ 'sessions.create.chatbotPreparing' | translate }}</span>
                    </span>
                    <span class="loading-spinner small" aria-hidden="true"></span>
                  </div>
                  }
                  }
                </div>
                @if (!chatbotQuery().trim() && readyChatbots().length > chatbotPreview) {
                <button type="button" class="btn btn-ghost btn-sm session-chatbot-more" (click)="showAllChatbots.set(!showAllChatbots())">
                  {{ (showAllChatbots() ? 'sessions.create.chatbotShowLess' : 'sessions.create.chatbotShowAll') | translate : { count: readyChatbots().length } }}
                </button>
                }
              </fieldset>

              @if (readyChatbots().length > 0) {
              <div class="form-group">
                <label class="form-label required" for="session-title">{{ 'sessions.create.name' | translate }}</label>
                <input id="session-title" name="title" class="form-input" [class.is-invalid]="attempted() && !title().trim()" [attr.aria-invalid]="(attempted() && !title().trim()) || null" type="text" maxlength="200" [(ngModel)]="title" [placeholder]="'sessions.create.namePlaceholder' | translate" />
              </div>
              }
              }
              }

              @case ('rooms') {
              <fieldset class="form-group">
                <legend class="form-label">{{ 'sessions.create.identification' | translate }}</legend>
                <!-- two cards side by side, built like the chatbot cards -->
                <div class="session-mode-grid">
                  @for (option of modeOptions; track option.id) {
                  <label class="session-choice session-mode-option" [class.is-selected]="mode() === option.id">
                    <input type="radio" name="mode" [value]="option.id" [checked]="mode() === option.id" (change)="chooseMode(option.id)" />
                    <span class="session-chatbot-check" aria-hidden="true"></span>
                    <span class="session-mode-label">{{ 'sessions.create.' + option.id | translate }}</span>
                    <span class="session-mode-desc">{{ 'sessions.create.' + option.id + 'Hint' | translate }}</span>
                    <span class="session-mode-next">{{ 'sessions.create.' + option.id + 'Next' | translate }}</span>
                  </label>
                  }
                </div>
              </fieldset>

              @if (mode() === 'named') {
              <!-- one field per room; Enter adds the next, a pasted list fills several -->
              <fieldset class="form-group">
                <legend class="form-label required">{{ 'sessions.create.roomNames' | translate }}</legend>
                <ol class="session-room-rows" [class.is-invalid]="attempted() && roomNames().length === 0">
                  @for (name of roomRows(); track $index; let i = $index) {
                  <li class="session-room-row" [class.is-duplicate]="duplicateRows().has(i)">
                    <span class="session-room-index" aria-hidden="true">{{ i + 1 }}</span>
                    <input
                      type="text"
                      class="form-input"
                      maxlength="100"
                      [value]="name"
                      [placeholder]="i === 0 ? ('sessions.create.roomNamePlaceholder' | translate) : ''"
                      [attr.aria-label]="'sessions.create.roomName' | translate : { n: i + 1 }"
                      [attr.aria-invalid]="duplicateRows().has(i) || null"
                      (input)="setRoomRow(i, $any($event.target).value)"
                      (keydown.enter)="addRoomRow(i, $event)"
                      (keydown.backspace)="removeEmptyRoomRow(i, $event)"
                      (paste)="pasteRoomRows(i, $event)"
                    />
                    @if (duplicateRows().has(i)) {
                    <span class="session-room-duplicate">{{ 'sessions.create.roomDuplicate' | translate }}</span>
                    }
                    <button
                      type="button"
                      class="session-room-remove"
                      [attr.aria-label]="'sessions.create.removeRoom' | translate : { n: i + 1 }"
                      [disabled]="roomRows().length === 1"
                      (click)="removeRoomRow(i)"
                    >
                      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12" /></svg>
                    </button>
                  </li>
                  }
                </ol>
                <div class="session-room-footer">
                  <button type="button" class="btn btn-ghost btn-sm" [disabled]="roomRows().length >= maxRooms" (click)="addRoomRow(roomRows().length - 1)">
                    {{ 'sessions.create.addRoom' | translate }}
                    <img src="/icons/plus.svg" alt="" width="16" height="16" aria-hidden="true" />
                  </button>
                  <span
                    class="form-hint session-room-counter"
                    [class.is-over]="roomNames().length > maxRooms"
                    aria-live="polite"
                    [attr.aria-label]="'sessions.create.roomNamesCount' | translate : { count: roomNames().length, max: maxRooms }"
                  >{{ roomNames().length }} / {{ maxRooms }}</span>
                </div>
              </fieldset>
              } @else {
              <div class="form-group">
                <label class="form-label required" for="session-count">{{ 'sessions.create.roomCount' | translate }}</label>
                <input id="session-count" name="count" class="form-input" [class.is-invalid]="attempted() && !roomsOk()" type="number" min="1" [max]="maxRooms" [(ngModel)]="roomCount" />
                <span class="form-hint">{{ 'sessions.create.roomCountHint' | translate }}</span>
              </div>
              }
              }

              @case ('welcome') {
              @if (chatbotDetail.error()) {
              <p class="form-error" role="alert">{{ 'sessions.errors.chatbotLoadFailed' | translate }}</p>
              }
              <app-session-welcome-form
                [chatbotName]="selectedChatbot()?.name ?? ''"
                [chatbotSuggestions]="chatbotSuggestions()"
                [chatbotOpeningQuestion]="chatbotOpeningQuestion()"
                [(draft)]="welcomeDraft"
              />
              }

              @case ('access') {
              <!-- a duration, counted from the launch; or a clock time today -->
              <fieldset class="form-group">
                <legend class="form-label required">{{ 'sessions.create.duration' | translate }}</legend>
                <div class="session-duration-grid">
                  @for (choice of durationChoices; track choice) {
                  <label class="session-choice session-duration-option" [class.is-selected]="endChoice() === choice">
                    <input type="radio" name="duration" [checked]="endChoice() === choice" (change)="chooseEnd(choice)" />
                    <span class="session-duration-label">
                      @if (choice === 'other') {
                      {{ 'sessions.create.durationOther' | translate }}
                      } @else {
                      {{ durationLabel(choice) }}
                      }
                    </span>
                    <span class="session-duration-end">
                      @if (choice !== 'other') {
                      {{ 'sessions.create.endsAround' | translate : { time: (now() + choice * 60000 | localizedDate : 'shortTime') } }}
                      } @else {
                      {{ 'sessions.create.durationOtherHint' | translate }}
                      }
                    </span>
                  </label>
                  }
                </div>
                @if (endChoice() === 'other') {
                <div class="session-end-time">
                  <label class="form-label" for="session-end-time">{{ 'sessions.create.endsAt' | translate }}</label>
                  <input id="session-end-time" name="endTime" class="form-input" [class.is-invalid]="attempted() && !endsAtOk()" type="time" [value]="customEndTime()" (input)="customEndTime.set($any($event.target).value)" />
                  @if (customEndsAt(); as end) {
                  <span class="form-hint">{{ (isTomorrow(end) ? 'sessions.create.endsTomorrow' : 'sessions.create.endsToday') | translate : { time: (end | localizedDate : 'shortTime') } }}</span>
                  }
                </div>
                }
                @if ((endChoice() === 'other' && customEndTime()) && !endsAtOk()) {
                <span class="form-error">{{ 'sessions.create.errors.endsAtRange' | translate : { hours: maxHours } }}</span>
                }
                <p class="form-hint">{{ 'sessions.create.startsOnLaunch' | translate }}</p>
              </fieldset>

              <!-- set once and rarely changed: folded away -->
              <details class="session-options">
                <summary>
                  {{ 'sessions.create.options' | translate }}
                  <span class="session-options-summary">· {{ 'sessions.create.language' | translate }} : {{ 'languages.' + language() | translate }}</span>
                </summary>
                <div class="form-group">
                  <label class="form-label" for="session-language">{{ 'sessions.create.language' | translate }}</label>
                  <select id="session-language" name="language" class="form-input" [(ngModel)]="language">
                    @for (lang of languages; track lang) {
                    <option [value]="lang">{{ 'languages.' + lang | translate }}</option>
                    }
                  </select>
                  <span class="form-hint">{{ 'sessions.create.languageHint' | translate }}</span>
                </div>
              </details>
              }

              @case ('review') {
              @let summaryEnd = endChoice() === 'other' ? customEndsAt() : now() + $any(endChoice()) * 60000;
              @let durationSummary = (endChoice() === 'other' ? '' : durationLabel($any(endChoice())) + ' · ') + ('sessions.create.endsAround' | translate : { time: (summaryEnd | localizedDate : 'shortTime') });
              <div class="session-review">
                <!-- the session as it will appear in the list, its key facts as pills -->
                <div class="session-review-hero">
                  @if (selectedChatbot(); as cb) {
                  <img class="session-avatar large" [src]="cb.avatar_url ?? personaAvatarUrl(cb.persona_type)" alt="" width="52" height="52" />
                  }
                  <div class="session-review-hero-text">
                    <p class="session-review-title">{{ title().trim() }}</p>
                    <p class="session-review-chatbot">{{ selectedChatbot()?.name }}</p>
                  </div>
                  <ul class="session-review-facts">
                    <li data-fact="rooms">{{ 'sessions.card.rooms' | pluralKey : roomTotal() | translate : { count: roomTotal() } }}</li>
                    <li data-fact="time">{{ durationSummary }}</li>
                  </ul>
                </div>

                <section class="session-review-block">
                  <header>
                    <h4>{{ 'sessions.create.steps.basics.label' | translate }}</h4>
                    <button type="button" class="btn-icon" [attr.aria-label]="'sessions.create.editStep' | translate : { step: ('sessions.create.steps.basics.label' | translate) }" (click)="editStep(1)">
                      <img src="/icons/edit.svg" alt="" width="16" height="16" />
                    </button>
                  </header>
                  <dl>
                    <div><dt>{{ 'sessions.create.chatbot' | translate }}</dt><dd>{{ selectedChatbot()?.name }}</dd></div>
                    <div><dt>{{ 'sessions.create.name' | translate }}</dt><dd>{{ title().trim() }}</dd></div>
                  </dl>
                </section>

                <section class="session-review-block">
                  <header>
                    <h4>{{ 'sessions.create.steps.rooms.label' | translate }}</h4>
                    <button type="button" class="btn-icon" [attr.aria-label]="'sessions.create.editStep' | translate : { step: ('sessions.create.steps.rooms.label' | translate) }" (click)="editStep(2)">
                      <img src="/icons/edit.svg" alt="" width="16" height="16" />
                    </button>
                  </header>
                  <dl>
                    <div><dt>{{ 'sessions.create.identification' | translate }}</dt><dd>{{ (mode() === 'named' ? 'sessions.create.named' : 'sessions.create.open') | translate }}</dd></div>
                    @if (mode() === 'named') {
                    <div>
                      <dt>{{ 'sessions.create.roomNames' | translate }}</dt>
                      <dd>
                        <ul class="session-review-chips">
                          @for (name of roomNames().slice(0, reviewChipLimit); track name) {
                          <li>{{ name }}</li>
                          }
                          @if (roomNames().length > reviewChipLimit) {
                          <li class="is-more">+{{ roomNames().length - reviewChipLimit }}</li>
                          }
                        </ul>
                      </dd>
                    </div>
                    } @else {
                    <div><dt>{{ 'sessions.create.roomCount' | translate }}</dt><dd>{{ roomCount() }}</dd></div>
                    }
                  </dl>
                </section>

                <section class="session-review-block">
                  <header>
                    <h4>{{ 'sessions.create.steps.welcome.label' | translate }}</h4>
                    <button type="button" class="btn-icon" [attr.aria-label]="'sessions.create.editStep' | translate : { step: ('sessions.create.steps.welcome.label' | translate) }" (click)="editStep(3)">
                      <img src="/icons/edit.svg" alt="" width="16" height="16" />
                    </button>
                  </header>
                  <dl>
                    <div>
                      <dt>{{ 'sessions.welcome.opening.title' | translate }}</dt>
                      <dd>
                        @if (reviewOpening().length > 0) {
                        <ul class="session-review-list">
                          @for (entry of reviewOpening(); track entry.lang) {
                          <li>
                            @if (entry.lang) {
                            <span class="review-language">{{ 'languages.' + entry.lang | translate }}</span>
                            }
                            <q>{{ entry.value }}</q>
                          </li>
                          }
                        </ul>
                        } @else {
                        <span class="is-empty">{{ 'sessions.welcome.opening.none' | translate }}</span>
                        }
                        @if (welcomeDraft().openingSource !== 'chatbot') {
                        <span class="welcome-modified">{{ 'sessions.welcome.modified' | translate }}</span>
                        }
                      </dd>
                    </div>
                    <div>
                      <dt>{{ 'sessions.welcome.suggestions.title' | translate }}</dt>
                      <dd>
                        @if (reviewSuggestions().length > 0) {
                        <ul class="session-review-list">
                          @for (entry of reviewSuggestions(); track entry.lang) {
                          <li>
                            @if (entry.lang) {
                            <span class="review-language">{{ 'languages.' + entry.lang | translate }}</span>
                            }
                            <ul class="session-review-list">
                              @for (suggestion of entry.value; track $index) {
                              <li>{{ suggestion }}</li>
                              }
                            </ul>
                          </li>
                          }
                        </ul>
                        } @else {
                        <span class="is-empty">{{ 'sessions.welcome.review.noSuggestions' | translate }}</span>
                        }
                        @if (welcomeDraft().suggestionSource === 'session') {
                        <span class="welcome-modified">{{ 'sessions.welcome.modified' | translate }}</span>
                        }
                      </dd>
                    </div>
                  </dl>
                </section>

                <section class="session-review-block">
                  <header>
                    <h4>{{ 'sessions.create.steps.access.label' | translate }}</h4>
                    <button type="button" class="btn-icon" [attr.aria-label]="'sessions.create.editStep' | translate : { step: ('sessions.create.steps.access.label' | translate) }" (click)="editStep(4)">
                      <img src="/icons/edit.svg" alt="" width="16" height="16" />
                    </button>
                  </header>
                  <dl>
                    <div><dt>{{ 'sessions.create.duration' | translate }}</dt><dd>{{ durationSummary }}</dd></div>
                    <div><dt>{{ 'sessions.create.language' | translate }}</dt><dd>{{ 'languages.' + language() | translate }}</dd></div>
                  </dl>
                </section>

                <p class="session-review-launch-hint">{{ 'sessions.create.launchHint' | translate }}</p>
              </div>
              }
              }

              @if (error()) {
              <p class="form-error" role="alert">{{ error() | translate }}</p>
              } @else if (attempted() && !canProceed()) {
              <!-- after a click on Next: what is missing on this step -->
              <p class="form-error session-step-error" [class.is-under-rooms]="stepId() === 'rooms' && mode() === 'named'" role="alert">{{ 'sessions.create.errors.' + stepId() | translate : { max: maxRooms } }}</p>
              }
            </div>
          </div>

          <div class="step-actions">
            <div class="actions-left">
              @if (currentStep() > 1 && !submitting()) {
              <button type="button" class="btn btn-secondary" (click)="previousStep()">
                <img src="/icons/chevron-left.svg" alt="" width="16" height="16" />
                {{ 'sessions.create.previous' | translate }}
              </button>
              } @else {
              <button type="button" class="btn btn-secondary" [routerLink]="['/sessions']">{{ 'sessions.create.cancel' | translate }}</button>
              }
            </div>

            <div class="actions-right">
              @if (noChatbots()) {
              <!-- nothing to go on with: the empty state offers the way out -->
              } @else if (!isLastStep()) {
              <button type="submit" class="btn btn-primary">
                @if (returnToReview()) {
                {{ 'sessions.create.backToReview' | translate }}
                } @else {
                {{ 'sessions.create.next' | translate }}
                }
                <img src="/icons/arrow-right.svg" alt="" width="16" height="16" />
              </button>
              } @else {
              <button type="submit" class="btn btn-primary" [disabled]="!canSubmit() || submitting()">
                @if (submitting()) {
                <div class="loading-spinner small"></div>
                {{ 'sessions.create.submitting' | translate }}
                } @else {
                {{ 'sessions.create.submit' | translate }}
                <img src="/icons/play.svg" alt="" width="16" height="16" aria-hidden="true" />
                }
              </button>
              }
            </div>
          </div>
        </div>
      </form>
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SessionCreateComponent implements OnInit {
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private chatbotService = inject(ChatbotService);
  private sessionService = inject(SessionService);
  private host: ElementRef<HTMLElement> = inject(ElementRef);
  private injector = inject(Injector);

  readonly maxRooms = MAX_ROOMS;
  readonly maxHours = MAX_SESSION_HOURS;
  readonly languages = INTERFACE_LANGUAGES;
  readonly steps = WIZARD_STEPS;
  readonly modeOptions: { id: SessionIdentificationMode }[] = [{ id: 'named' }, { id: 'open' }];

  chatbots = signal<ChatbotI[]>([]);
  // ready chatbots, the most recently edited first
  readyChatbots = computed(() =>
    this.chatbots()
      .filter((cb) => cb.status === ChatbotStatus.READY)
      .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))
  );
  // documents still processing: listed greyed out, not choosable
  preparingChatbots = computed(() => this.chatbots().filter((cb) => cb.status === ChatbotStatus.PROCESSING));
  chatbotsLoading = signal(true);
  // no chatbot ready or on its way: the step shows how to make one
  noChatbots = computed(
    () => !this.chatbotsLoading() && this.readyChatbots().length === 0 && this.preparingChatbots().length === 0
  );
  // Past this many, the picker shows a search and only the most recent ones
  // until "Show all".
  readonly chatbotPreview = CHATBOT_PREVIEW;
  personaAvatarUrl = personaAvatarUrl;
  chatbotQuery = signal('');
  showAllChatbots = signal(false);
  visibleChatbots = computed(() => {
    const all = this.readyChatbots();
    const query = this.chatbotQuery().trim().toLocaleLowerCase();
    if (query) {
      return all.filter((cb) => `${cb.name} ${cb.description ?? ''}`.toLocaleLowerCase().includes(query));
    }
    if (this.showAllChatbots() || all.length <= CHATBOT_PREVIEW) return all;
    const shown = all.slice(0, CHATBOT_PREVIEW);
    // the chosen one stays in sight even when it is an older chatbot
    const chosen = all.find((cb) => cb.id === this.chatbotId());
    return chosen && !shown.includes(chosen) ? [...shown.slice(0, -1), chosen] : shown;
  });
  selectedChatbot = computed(() => this.chatbots().find((cb) => cb.id === this.chatbotId()));
  // The list has no suggestions or opening question: load the chosen one.
  chatbotDetail = rxResource({
    params: () => this.chatbotId() || undefined,
    stream: ({ params }) => this.chatbotService.getChatbotById(params),
  });
  chatbotSuggestions = computed<LocalizedSuggestions>(() =>
    this.chatbotDetail.hasValue() ? this.chatbotDetail.value().prompt_suggestions : {}
  );
  chatbotOpeningQuestion = computed<LocalizedText>(() =>
    this.chatbotDetail.hasValue() ? this.chatbotDetail.value().opening_question : {}
  );

  // Next was clicked with something missing on this step: errors show
  attempted = signal(false);
  // came from the review's pencil: Next goes back to the review
  returnToReview = signal(false);
  readonly reviewChipLimit = 12;
  roomTotal = computed(() => (this.mode() === 'named' ? this.roomNames().length : this.roomCount()));
  // what the students will see, for the review: each language that has text,
  // or one line when it is the same in every language
  reviewOpening = computed(() =>
    languageEntries(compactText(shownOpeningQuestion(this.welcomeDraft(), this.chatbotOpeningQuestion())))
  );
  reviewSuggestions = computed(() =>
    languageEntries(compactSuggestions(shownSuggestions(this.welcomeDraft(), this.chatbotSuggestions())))
  );
  // 1-based, as shown in the step badge.
  currentStep = signal(1);
  stepId = computed(() => WIZARD_STEPS[this.currentStep() - 1].id);
  isLastStep = computed(() => this.currentStep() === WIZARD_STEPS.length);

  chatbotId = signal('');
  title = signal('');
  mode = signal<SessionIdentificationMode>('named');
  // one entry per room field; blanks and repeats are dropped in roomNames
  roomRows = signal<string[]>(['']);
  roomCount = signal(1);
  // A duration in minutes, counted from the launch (not from opening the
  // wizard), or 'other' for a clock time (today, or tomorrow if already past).
  readonly durationChoices = DURATION_CHOICES;
  endChoice = signal<number | 'other'>(DEFAULT_DURATION);
  customEndTime = signal('');
  // for the "ends around 15:40" previews
  now = nowSignal(30_000);
  customEndsAt = computed(() => endFromClockTime(this.customEndTime(), this.now()));
  // starts on the language the interface is shown in
  language = signal<InterfaceLanguage>(injectInterfaceLanguage()());
  welcomeDraft = signal<WelcomeDraft>(welcomeDraftFrom(CHATBOT_WELCOME));

  submitting = signal(false);
  error = signal<string | null>(null);

  roomNames = computed(() => parseRoomNames(this.roomRows().join('\n')));
  // rows repeating an earlier name (case-insensitive): flagged, not created twice
  duplicateRows = computed(() => {
    const seen = new Set<string>();
    const dupes = new Set<number>();
    this.roomRows().forEach((raw, i) => {
      const key = raw.trim().toLocaleLowerCase();
      if (!key) return;
      if (seen.has(key)) dupes.add(i);
      seen.add(key);
    });
    return dupes;
  });
  // The chatbot must be READY: `?chatbot=` and `?from=` can set any id.
  basicsOk = computed(
    () => this.readyChatbots().some((cb) => cb.id === this.chatbotId()) && !!this.title().trim()
  );
  roomsOk = computed(() =>
    this.mode() === 'named'
      ? this.roomNames().length >= 1 && this.roomNames().length <= MAX_ROOMS
      : this.roomCount() >= 1 && this.roomCount() <= MAX_ROOMS
  );
  endsAtOk = computed(() => {
    if (this.endChoice() !== 'other') return true;
    const end = this.customEndsAt();
    return !!end && endsAtIsValid(end, new Date(this.now()), MAX_SESSION_HOURS);
  });
  welcomeOk = computed(() => welcomeDraftIsValid(this.welcomeDraft()));
  canSubmit = computed(() => this.basicsOk() && this.roomsOk() && this.welcomeOk() && this.endsAtOk());

  // Whether the current step is filled in enough to move to the next one.
  canProceed = computed(() => {
    switch (this.stepId()) {
      case 'basics':
        return this.basicsOk();
      case 'rooms':
        return this.roomsOk();
      case 'welcome':
        return this.welcomeOk();
      case 'access':
        return this.endsAtOk();
      case 'review':
        return this.canSubmit();
    }
  });

  constructor() {
    // a chatbot still processing its documents becomes choosable on its own
    effect((onCleanup) => {
      if (this.preparingChatbots().length === 0) return;
      const timer = setTimeout(() => this.loadChatbots(), CHATBOTS_POLL_MS);
      onCleanup(() => clearTimeout(timer));
    });
  }

  ngOnInit(): void {
    this.loadChatbots();
    const params = this.route.snapshot.queryParamMap;
    const chatbot = params.get('chatbot');
    if (chatbot) this.chatbotId.set(chatbot);
    const from = params.get('from');
    if (from) this.prefillFrom(from);
  }

  setRoomRow(index: number, value: string): void {
    this.roomRows.update((rows) => rows.map((r, i) => (i === index ? value : r)));
  }

  // Enter in a field (or "Add a room"): a new empty field right after it.
  addRoomRow(index: number, event?: Event): void {
    event?.preventDefault();
    if (this.roomRows().length >= MAX_ROOMS) return;
    this.roomRows.update((rows) => [...rows.slice(0, index + 1), '', ...rows.slice(index + 1)]);
    this.focusRoomRow(index + 1);
  }

  removeRoomRow(index: number): void {
    if (this.roomRows().length === 1) return;
    this.roomRows.update((rows) => rows.filter((_, i) => i !== index));
    this.focusRoomRow(Math.max(0, index - 1));
  }

  // Backspace in an empty field removes it and goes back to the one above.
  removeEmptyRoomRow(index: number, event: Event): void {
    if (this.roomRows()[index] !== '' || this.roomRows().length === 1) return;
    event.preventDefault();
    this.removeRoomRow(index);
  }

  // A pasted list (one name per line, e.g. a spreadsheet column) fills this
  // field and the ones after it.
  pasteRoomRows(index: number, event: ClipboardEvent): void {
    const lines = (event.clipboardData?.getData('text') ?? '')
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    if (lines.length < 2) return;
    event.preventDefault();
    this.roomRows.update((rows) => {
      const before = rows.slice(0, index);
      const after = rows.slice(index + 1).filter((r) => r.trim());
      return [...before, ...lines, ...after].slice(0, MAX_ROOMS);
    });
    this.focusRoomRow(Math.min(index + lines.length, this.roomRows().length) - 1);
  }

  private focusRoomRow(index: number): void {
    afterNextRender(
      () => {
        const inputs = this.host.nativeElement.querySelectorAll<HTMLInputElement>('.session-room-row input');
        inputs[index]?.focus();
      },
      { injector: this.injector }
    );
  }

  private loadChatbots(): void {
    this.chatbotService.getChatbots().subscribe({
      next: (chatbots) => {
        this.chatbots.set(chatbots);
        this.chatbotsLoading.set(false);
        // only one to choose from: chosen already
        const ready = this.readyChatbots();
        if (!this.chatbotId() && ready.length === 1) this.chatbotId.set(ready[0].id);
      },
      error: (err) => {
        console.error('Error loading chatbots:', err);
        this.chatbotsLoading.set(false);
        this.error.set('sessions.errors.loadFailed');
      },
    });
  }

  // Re-run: copy the configuration of a past session, with a fresh end time.
  private prefillFrom(sessionId: string): void {
    this.sessionService.get(sessionId).subscribe({
      next: (session) => {
        if (session.chatbot_id) this.chatbotId.set(session.chatbot_id);
        this.title.set(session.title);
        // same length as last time, as the nearest choice
        const minutes = (Date.parse(session.ends_at) - Date.parse(session.created_at)) / 60_000;
        if (minutes > 0) {
          const nearest = DURATION_CHOICES.filter((c): c is number => c !== 'other').reduce((best, c) =>
            Math.abs(c - minutes) < Math.abs(best - minutes) ? c : best
          );
          this.endChoice.set(nearest);
        }
        this.mode.set(session.identification_mode);
        this.language.set(session.language);
        this.welcomeDraft.set(welcomeDraftFrom(session.welcome));
        if (session.identification_mode === 'named') {
          const names = session.rooms.map((r) => r.name ?? '').filter((n) => n.trim());
          this.roomRows.set(names.length ? names : ['']);
        } else {
          this.roomCount.set(session.rooms.length);
        }
      },
      error: (err) => {
        console.error('Error loading session to re-run:', err);
        this.error.set('sessions.errors.loadFailed');
      },
    });
  }

  // Next is always clickable: with something missing, it says what instead
  // of moving on.
  nextStep(): void {
    if (this.isLastStep()) return;
    if (!this.canProceed()) {
      this.attempted.set(true);
      return;
    }
    this.attempted.set(false);
    if (this.returnToReview()) {
      // a fix made from the review: straight back to it
      this.returnToReview.set(false);
      this.currentStep.set(WIZARD_STEPS.length);
      return;
    }
    this.currentStep.update((step) => step + 1);
  }

  // The pencil of a review block: that step, then back to the review.
  editStep(step: number): void {
    this.returnToReview.set(true);
    this.attempted.set(false);
    this.currentStep.set(step);
  }

  chooseMode(mode: SessionIdentificationMode): void {
    this.mode.set(mode);
    // naming rooms: ready to type the first one
    if (mode === 'named') this.focusRoomRow(0);
  }

  previousStep(): void {
    this.attempted.set(false);
    if (this.currentStep() > 1) {
      this.currentStep.update((step) => step - 1);
    }
  }

  // Only steps already reached can be revisited from the progress bar.
  goToStep(step: number): void {
    if (step >= 1 && step <= this.currentStep() && !this.submitting()) {
      this.attempted.set(false);
      this.currentStep.set(step);
    }
  }

  chooseEnd(choice: number | 'other'): void {
    this.endChoice.set(choice);
    if (choice === 'other' && !this.customEndTime()) {
      // start from the end the default duration would give
      const end = new Date(Date.now() + DEFAULT_DURATION * 60_000);
      this.customEndTime.set(toDatetimeLocal(end).slice(11, 16));
    }
  }

  durationLabel(minutes: number): string {
    const h = Math.floor(minutes / 60);
    const m = minutes % 60;
    if (h === 0) return `${m} min`;
    return m === 0 ? `${h} h` : `${h} h ${String(m).padStart(2, '0')}`;
  }

  isTomorrow(date: Date): boolean {
    return date.getDate() !== new Date(this.now()).getDate();
  }

  // the end time, computed at launch so the time spent in the wizard counts for nothing
  private endsAt(): Date {
    const choice = this.endChoice();
    if (choice === 'other') return endFromClockTime(this.customEndTime(), Date.now()) ?? new Date();
    return new Date(Date.now() + choice * 60_000);
  }

  submit(): void {
    if (!this.canSubmit() || this.submitting()) return;
    this.submitting.set(true);
    this.error.set(null);
    const body: SupervisedSessionCreate = {
      chatbot_id: this.chatbotId(),
      title: this.title().trim(),
      identification_mode: this.mode(),
      language: this.language(),
      ends_at: this.endsAt().toISOString(),
      rooms:
        this.mode() === 'named'
          ? { count: null, names: this.roomNames() }
          : { count: this.roomCount(), names: null },
      welcome: sessionWelcomeFrom(this.welcomeDraft()),
    };
    this.sessionService.create(body).subscribe({
      next: (session) => this.router.navigate(['/sessions', session.id], { queryParams: { links: 1 } }),
      error: (err) => {
        console.error('Error creating session:', err);
        this.submitting.set(false);
        this.error.set('sessions.errors.createFailed');
      },
    });
  }
}
