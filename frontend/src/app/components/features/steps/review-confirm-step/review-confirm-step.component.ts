import {
  Component,
  computed,
  input,
  output,
  ChangeDetectionStrategy,
} from '@angular/core';

import { TranslatePipe } from '@ngx-translate/core';
import { WizardData } from '../../new-chatbot/new-chatbot.component';
import { personaAvatarUrl } from '../../../../core/persona-avatar';
import { compactSuggestions, compactText, languageEntries } from '../../../../core/interface-language';

@Component({
  selector: 'app-review-confirm-step',
  template: `
    <div class="step-container">
      <div class="review-content">
        <div class="review-sections">
          <div class="review-section">
            <!-- each block: its title and a pencil back to its step -->
            <div class="review-section-header">
              <h4 class="section-title">{{ 'newChatbot.review.basicInfo' | translate }}</h4>
              <button type="button" class="btn-icon" [attr.aria-label]="'newChatbot.review.edit' | translate : { step: ('newChatbot.review.basicInfo' | translate) }" (click)="editStep.emit(1)">
                <img src="/icons/edit.svg" alt="" width="16" height="16" />
              </button>
            </div>
            <div class="review-items">
              <div class="infos">
                <div class="review-item">
                  <span class="item-label">{{ 'newChatbot.review.chatbotName' | translate }}</span>
                  <span class="item-value">{{ data().name }}</span>
                </div>
                <div class="review-item">
                  <span class="item-label">{{ 'newChatbot.basicInfo.description' | translate }}</span>
                  <span class="item-value" [class.is-empty]="!data().description.trim()">
                    {{ data().description.trim() || ('newChatbot.review.none' | translate) }}
                  </span>
                </div>
              </div>
            </div>
          </div>

          <div class="review-section">
            <div class="review-section-header">
              <h4 class="section-title">{{ 'newChatbot.review.configuration' | translate }}</h4>
              <button type="button" class="btn-icon" [attr.aria-label]="'newChatbot.review.edit' | translate : { step: ('newChatbot.review.configuration' | translate) }" (click)="editStep.emit(2)">
                <img src="/icons/edit.svg" alt="" width="16" height="16" />
              </button>
            </div>
            <div class="review-items">
              <div class="review-item">
                <div class="avatar">
                  <img [src]="avatar()" alt="" />
                </div>
                <div class="description">
                  <span class="item-label">{{ 'newChatbot.review.chatbotType' | translate }}</span>
                  <span class="item-value">
                    @if (data().chatbotType === 'assistant') {
                    {{ 'newChatbot.review.assistantType' | translate }}
                    } @else if (data().chatbotType === 'teacher') {
                    {{ 'newChatbot.review.teacherType' | translate }}
                    } @else if (data().chatbotType === 'studycompanion') {
                    {{ 'newChatbot.review.studyBuddyType' | translate }}
                    } @else {
                    {{ 'newChatbot.review.customType' | translate }}
                    }
                  </span>
                  @if (data().chatbotType === 'custom' && data().customPersona.trim()) {
                  <span class="item-value review-persona">{{ data().customPersona.trim() }}</span>
                  }
                </div>
              </div>
              <!-- everything set on step 2, not just the personality -->
              <div class="review-item">
                <span class="item-label">{{ 'editChatbot.openingQuestion' | translate }}</span>
                @if (openingQuestions().length > 0) {
                <ul class="item-value review-list">
                  @for (entry of openingQuestions(); track entry.lang) {
                  <li>
                    @if (entry.lang) {
                    <span class="review-language">{{ 'languages.' + entry.lang | translate }}</span>
                    }
                    {{ entry.value }}
                  </li>
                  }
                </ul>
                } @else {
                <span class="item-value is-empty">{{ 'newChatbot.review.none' | translate }}</span>
                }
              </div>
              <div class="review-item">
                <span class="item-label">{{ 'editChatbot.promptSuggestions' | translate }}</span>
                @if (suggestions().length > 0) {
                <ul class="item-value review-list">
                  @for (entry of suggestions(); track entry.lang) {
                  <li>
                    @if (entry.lang) {
                    <span class="review-language">{{ 'languages.' + entry.lang | translate }}</span>
                    }
                    <ul class="review-list">
                      @for (suggestion of entry.value; track $index) {
                      <li>{{ suggestion }}</li>
                      }
                    </ul>
                  </li>
                  }
                </ul>
                } @else {
                <span class="item-value is-empty">{{ 'newChatbot.review.none' | translate }}</span>
                }
              </div>
              <div class="review-item">
                <span class="item-label">{{ 'newChatbot.review.citations' | translate }}</span>
                <span class="item-value">
                  {{ (data().citeSources ? 'newChatbot.review.on' : 'newChatbot.review.off') | translate }}
                </span>
              </div>
            </div>
          </div>
        </div>

        @if (!isProcessing()) {
        <div class="processing-notice">
          <div class="notice-icon">
            <img src="/icons/info.svg" alt="Info" width="20" height="20" />
          </div>
          <div class="notice-content">
            <h5>{{ 'newChatbot.review.sourcesNoticeTitle' | translate }}</h5>
            <p>
              {{ 'newChatbot.review.sourcesNoticeDescription' | translate }}
            </p>
          </div>
        </div>
        } @else {
        <div class="processing-status">
          <div class="loading-spinner"></div>
          <h5>{{ 'newChatbot.review.creatingChatbot' | translate }}</h5>
          <p>{{ 'newChatbot.review.pleaseWait' | translate }}</p>
        </div>
        }

        @if (createFailed()) {
        <div class="create-error-notice" role="alert">
          <span class="create-error-icon warning-mask-icon" aria-hidden="true"></span>
          <p>{{ 'newChatbot.createFailed' | translate }}</p>
        </div>
        }
      </div>
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
})
export class ReviewConfirmStepComponent {
  data = input.required<WizardData>();
  isProcessing = input.required<boolean>();
  // the last create request failed; shown under the sources notice
  createFailed = input.required<boolean>();

  // the pencil of a block: the wizard opens that step (1 or 2)
  editStep = output<number>();

  avatar = computed(() => personaAvatarUrl(this.data().chatbotType));
  // blank rows and languages are dropped on creation, so they are not shown either
  openingQuestions = computed(() => languageEntries(compactText(this.data().openingQuestion)));
  suggestions = computed(() => languageEntries(compactSuggestions(this.data().promptSuggestions)));
}
