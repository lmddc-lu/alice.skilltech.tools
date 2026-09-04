import {
  Component,
  input,
  output,
  computed,
  ChangeDetectionStrategy,
} from '@angular/core';

import { FormsModule } from '@angular/forms';
import { TranslatePipe } from '@ngx-translate/core';
import { WizardData } from '../../new-chatbot/new-chatbot.component';

@Component({
  selector: 'app-review-confirm-step',
  template: `
    <div class="step-container">
      <div class="review-content">
        <div class="review-sections">
          <div class="review-section">
            <h4 class="section-title">
              {{ 'newChatbot.review.basicInfo' | translate }}
            </h4>
            <div class="review-items">
              <div class="infos">
                <div class="review-item">
                  <span class="item-label">{{
                    'newChatbot.review.chatbotName' | translate
                  }}</span>
                  <span class="item-value">{{ data().name }}</span>
                </div>
                <div class="review-item">
                  <span class="item-label">Description:</span>
                  <span class="item-value"
                    > {{data().description}}</span
                  >
                </div>
              </div>
            </div>
          </div>

          <div class="review-section">
            <h4 class="section-title">
              {{ 'newChatbot.review.courseSelection' | translate }}
            </h4>
            <div class="review-items">
              <div class="review-item">
                <span class="item-label">{{
                  'newChatbot.review.selectedCourses' | translate
                }}</span>
                <span class="item-value">
                  {{ selectedCoursesCount() }}
                  {{ 'newChatbot.review.courses' | translate }}
                </span>
              </div>
              <div class="course-list">
                @for (course of selectedCourses(); track course.id) {
                <span class="course-tag">{{ course.shortname }}</span>
                }
              </div>
            </div>
            <div class="review-items">
              <div class="review-item">
                <div class="avatar">
                  @if (data().chatbotType === 'assistant') {
                    <img src="/icons/avatar3.png" alt="Assistant" />
                  } @else if (data().chatbotType === 'teacher') {
                    <img src="/icons/avatar1.png" alt="Teacher" />
                  } @else if (data().chatbotType === 'studycompanion') {
                    <img src="/icons/avatar2.png" alt="Study Companion" />
                  } @else {
                    <img src="/icons/avatar4.png" alt="Custom" />
                  }
                </div>
                <div class="description">
                  <span class="item-label">{{
                    'newChatbot.review.chatbotType' | translate
                  }}</span>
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
                </div>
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

        @if (!isProcessing()) {
        <div class="confirmation-section">
          <label class="confirmation-checkbox">
            <input type="checkbox" class="st2" [ngModel]="confirmed" (ngModelChange)="onConfirmedChange($event)" />
            <span>{{ 'newChatbot.review.confirmationText' | translate }}</span>
          </label>
        </div>
        }
      </div>
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, FormsModule],
})
export class ReviewConfirmStepComponent {
  data = input.required<WizardData>();
  isProcessing = input.required<boolean>();

  confirmedChange = output<boolean>();

  confirmed = false;

  onConfirmedChange(value: boolean): void {
    this.confirmed = value;
    this.confirmedChange.emit(value);
  }

  selectedCourses = computed(() => {
    const data = this.data();
    return data.courses.filter((course) =>{
      return data.selectedCourses.includes(course.id.toString());
    }
    );
  });

  selectedCoursesCount = computed(() => this.selectedCourses().length);

  selectedContentTypes = computed(() => {
    const types = this.data().contentTypes;
    const selected: string[] = [];

    if (types.pdf) selected.push('PDF');
    if (types.presentations) selected.push('Presentations');
    if (types.web) selected.push('Web Content');
    if (types.forums) selected.push('Forums');
    if (types.scorm) selected.push('SCORM');
    if (types.glossaries) selected.push('Glossaries');
    if (types.books) selected.push('Books');
    if (types.wiki) selected.push('Wiki');

    return selected;
  });

  totalSelectedItems = computed(() => {
    return this.data().selectedContent.reduce(
      (total, course) =>
        total + course.items.filter((item) => item.selected).length,
      0
    );
  });

  totalContentSize = computed(() => {
    return this.data().selectedContent.reduce(
      (total, course) =>
        total +
        course.items
          .filter((item) => item.selected)
          .reduce((sum, item) => sum + (item.size || 0), 0),
      0
    );
  });

  uploadedFilesSize = computed(() => {
    const filesSize = this.data().uploadedFiles.reduce(
      (total, file) => total + file.size,
      0
    );
    // Approximate text bytes as char count (UTF-8 downstream).
    const textSize = (this.data().textEntries || []).reduce(
      (total, entry) => total + entry.content.length,
      0
    );
    return filesSize + textSize;
  });

  reviewItemsTotal = computed(
    () =>
      this.data().uploadedFiles.length + (this.data().textEntries || []).length
  );

  totalContentItems = computed(() => {
    return this.totalSelectedItems() + this.reviewItemsTotal();
  });

  formatSize(bytes: number): string {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return Math.round((bytes / Math.pow(k, i)) * 100) / 100 + ' ' + sizes[i];
  }

  getFileIcon(type: string): string {
    if (type.includes('pdf')) return '/icons/file.svg';
    if (type.includes('word')) return '/icons/file.svg';
    if (type.includes('powerpoint') || type.includes('presentation'))
      return '/icons/monitor.svg';
    return '/icons/file.svg';
  }
}
