import {
  Component,
  signal,
  computed,
  inject,
  ChangeDetectionStrategy,
} from '@angular/core';

import { Router } from '@angular/router';
import { HttpClient } from '@angular/common/http';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { BasicInfoStepComponent } from '../steps/basic-info-step/basic-info-step.component';
import { ChatbotConfigStepComponent } from '../steps/chatbot-config-step/chatbot-config-step.component';
import { ReviewConfirmStepComponent } from '../steps/review-confirm-step/review-confirm-step.component';
import { SourceTypeStepComponent } from '../steps/source-type-step/source-type-step.component';
import { FileUploadStepComponent } from '../steps/file-upload-step/file-upload-step.component';
import { ChatbotService } from '../../../services/chatbot/chatbot.service';
import { firstValueFrom } from 'rxjs';

export interface WizardData {
  name: string;
  description: string;

  chatbotType: 'assistant' | 'teacher' | 'studycompanion' | 'custom';
  customPersona: string;
  promptSuggestions: string[];
  citeSources: boolean;
}

interface WizardStep {
  id: string;
  number: number;
  label: string;
  description: string;
  icon: string;
}

// Data sources are linked afterwards from the library, in the edit panel.
const WIZARD_STEPS: WizardStep[] = [
  {
    id: 'basicInfo',
    number: 1,
    label: 'newChatbot.stepLabels.2',
    description: 'newChatbot.stepDescriptions.2',
    icon: 'session-chatbot.svg',
  },
  {
    id: 'configuration',
    number: 2,
    label: 'newChatbot.stepLabels.5',
    description: 'newChatbot.stepDescriptions.5',
    icon: 'chatbot-persona.svg',
  },
  {
    id: 'review',
    number: 3,
    label: 'newChatbot.stepLabels.6',
    description: 'newChatbot.stepDescriptions.6',
    icon: 'session-review.svg',
  },
];

@Component({
  selector: 'app-new-chatbot',
  templateUrl: './new-chatbot.component.html',
  styleUrl: './new-chatbot.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BasicInfoStepComponent,
    ChatbotConfigStepComponent,
    ReviewConfirmStepComponent,
    SourceTypeStepComponent,
    FileUploadStepComponent,
    TranslatePipe
],
})
export class NewChatbotComponent {
  private router = inject(Router);
  private chatbotService = inject(ChatbotService);
  private translate = inject(TranslateService);

  currentStep = signal(1);
  isProcessing = signal(false);
  reviewConfirmed = signal(false);

  wizardData = signal<WizardData>({
    name: '',
    description: '',
    chatbotType: 'assistant',
    customPersona: '',
    promptSuggestions: [],
    citeSources: true,
  });

  visibleSteps = computed(() => WIZARD_STEPS);

      {
        id: 'additionalFiles',
        number: 4,
        label: 'newChatbot.stepLabels.4',
        description: 'newChatbot.stepDescriptions.4',
        icon: 'icon-moodle-step-6.svg',
      },
      {
        id: 'configuration',
        number: 5,
        label: 'newChatbot.stepLabels.5',
        description: 'newChatbot.stepDescriptions.5',
        icon: 'icon-moodle-step-4.svg',
      },
      {
        id: 'review',
        number: 6,
        label: 'newChatbot.stepLabels.6',
        description: 'newChatbot.stepDescriptions.6',
        icon: 'icon-moodle-step-7.svg',
      },
    ];
  }

  private getFileUploadSteps(): WizardStep[] {
    return [
      {
        id: 'sourceType',
        number: 1,
        label: 'newChatbot.stepLabels.1',
        description: 'newChatbot.stepDescriptions.1',
        icon: 'icon-file-step-1.svg',
      },
      {
        id: 'basicInfo',
        number: 2,
        label: 'newChatbot.stepLabels.2',
        description: 'newChatbot.stepDescriptions.2',
        icon: 'icon-file-step-2.svg',
      },
      {
        id: 'fileUpload',
        number: 3,
        label: 'newChatbot.stepLabels.7',
        description: 'newChatbot.stepDescriptions.7',
        icon: 'icon-file-step-3.svg',
      },
      {
        id: 'configuration',
        number: 4,
        label: 'newChatbot.stepLabels.5',
        description: 'newChatbot.stepDescriptions.5',
        icon: 'icon-file-step-4.svg',
      },
      {
        id: 'review',
        number: 5,
        label: 'newChatbot.stepLabels.6',
        description: 'newChatbot.stepDescriptions.6',
        icon: 'icon-file-step-5.svg',
      },
    ];
  }

  visibleSteps = computed(() => {
    const sourceType = this.wizardData().sourceType;
    return sourceType === 'moodle'
      ? this.getMoodleSteps()
      : this.getFileUploadSteps();
  });

  getCurrentStepId = computed(() => {
    const step = WIZARD_STEPS.find((s) => s.number === this.currentStep());
    return step?.id || 'basicInfo';
  });

  stepTitle = computed(() => {
    const step = WIZARD_STEPS.find((s) => s.number === this.currentStep());
    return step?.label || '';
  });

  stepDescription = computed(() => {
    const step = WIZARD_STEPS.find((s) => s.number === this.currentStep());
    return step?.description || '';
  });

  canProceed = computed(() => {
    const stepId = this.getCurrentStepId();
    const data = this.wizardData();

    switch (stepId) {
      case 'basicInfo':
        return data.name.trim() !== '';

      case 'configuration':
        return true;

      case 'review':
        return true;

      case 'review':
        return this.reviewConfirmed();

      default:
        return false;
    }
  });

  nextStep(): void {
    if (this.canProceed() && this.currentStep() < this.visibleSteps().length) {
      this.currentStep.update((step) => step + 1);
    }
  }

  previousStep(): void {
    if (this.currentStep() > 1) {
      this.currentStep.update((step) => step - 1);
    }
  }

  goToStep(step: number): void {
    if (
      step <= this.currentStep() &&
      step >= 1 &&
      step <= this.visibleSteps().length
    ) {
      this.currentStep.set(step);
    }
  }

  goToDashboard(): void {
    if (this.hasUnsavedChanges()) {
      if (confirm(this.translate.instant('newChatbot.warningNotSaved'))) {
        this.router.navigate(['/dashboard']);
      }
    } else {
      this.router.navigate(['/dashboard']);
    }
  }

  updateWizardData(partialData: Partial<WizardData>): void {
    this.wizardData.update((data) => ({ ...data, ...partialData }));
  }


  async submitChatbot(): Promise<void> {
    if (!this.canProceed() || this.isProcessing()) return;

    this.isProcessing.set(true);

    try {
      const data = this.wizardData();

      const created = await firstValueFrom(
        this.chatbotService.createChatbot({
          name: data.name,
          description: data.description,
          chatbotType: data.chatbotType,
          customPersona:
            data.chatbotType === 'custom' ? data.customPersona : undefined,
          promptSuggestions: compactSuggestions(data.promptSuggestions),
          openingQuestion: compactText(data.openingQuestion),
          citeSources: data.citeSources,
        })
      );

      if (data.sourceType === 'files') {
        const completedFiles = data.uploadedFiles
          .filter((f) => f.status === 'completed')
          .map((f) => f.file);

        await firstValueFrom(
          this.chatbotService.createChatbotFromFiles({
            name: data.name,
            description: data.description,
            chatbotType: data.chatbotType,
            customPersona: data.chatbotType === 'custom' ? data.customPersona : undefined,
            promptSuggestions: data.promptSuggestions.filter(s => s.trim().length > 0),
            citeSources: data.citeSources,
            files: completedFiles,
            textEntries,
            forceOcr: data.forceOcr,
          })
        );
      } else {
        const additionalFiles = data.uploadedFiles
          .filter((f) => f.status === 'completed')
          .map((f) => f.file);

        await firstValueFrom(
          this.chatbotService.createChatbotFromMoodle({
            name: data.name,
            description: data.description,
            chatbotType: data.chatbotType,
            customPersona: data.chatbotType === 'custom' ? data.customPersona : undefined,
            promptSuggestions: data.promptSuggestions.filter(s => s.trim().length > 0),
            citeSources: data.citeSources,
            moodleUrl: data.moodleUrl,
            moodleToken: data.moodleToken,
            courseIds: data.selectedCourses,
            files: additionalFiles.length > 0 ? additionalFiles : undefined,
            textEntries: textEntries.length > 0 ? textEntries : undefined,
            forceOcr: data.forceOcr,
          })
        );
      }

      this.router.navigate(['/dashboard'], {
        queryParams: { created: true },
      });
    } catch (error) {
      console.error('Error creating chatbot:', error);
      alert('Failed to create chatbot. Please try again.');
    } finally {
      this.isProcessing.set(false);
    }
  }

  private hasUnsavedChanges(): boolean {
    const data = this.wizardData();
    return (
      data.name.trim() !== '' ||
      data.moodleUrl.trim() !== '' ||
      data.moodleToken.trim() !== '' ||
      data.selectedCourses.length > 0 ||
      data.uploadedFiles.length > 0 ||
      (data.textEntries || []).length > 0
    );
  }
}
