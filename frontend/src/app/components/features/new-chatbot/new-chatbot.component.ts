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
import {
  ChatbotImportResponse,
  ChatbotService,
  IMPORT_MAX_ARCHIVE_BYTES,
  ImportProblem,
} from '../../../services/chatbot/chatbot.service';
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

  // "Import from archive", offered on the first step instead of the wizard
  importMode = signal(false);
  archiveFile = signal<File | null>(null);
  // a file is dragged over the drop zone
  isDraggingArchive = signal(false);
  isImporting = signal(false);
  // sizes of an archive over the import cap, already formatted
  archiveTooLarge = signal<{ size: string; limit: string } | null>(null);
  importProblems = signal<ImportProblem[]>([]);
  importErrorKey = signal<string | null>(null);
  importResult = signal<ChatbotImportResponse | null>(null);

  canImport = computed(
    () =>
      this.archiveFile() !== null &&
      this.archiveTooLarge() === null &&
      !this.isImporting()
  );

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

  startImport(): void {
    this.resetImport();
    this.importMode.set(true);
  }

  cancelImport(): void {
    this.resetImport();
    this.importMode.set(false);
  }

  onArchiveSelected(event: Event): void {
    const inputElement = event.target as HTMLInputElement;
    const file = inputElement.files?.[0] ?? null;
    // cleared so picking the same file again fires a change event
    inputElement.value = '';
    if (!file) return;
    this.selectArchive(file);
  }

  onArchiveDragOver(event: DragEvent): void {
    // without preventDefault the browser refuses the drop
    event.preventDefault();
    if (this.isImporting()) return;
    this.isDraggingArchive.set(true);
  }

  onArchiveDragLeave(event: DragEvent): void {
    // moving over a child of the drop zone also fires dragleave on it
    const zone = event.currentTarget as HTMLElement;
    if (event.relatedTarget instanceof Node && zone.contains(event.relatedTarget)) {
      return;
    }
    this.isDraggingArchive.set(false);
  }

  onArchiveDrop(event: DragEvent): void {
    // without preventDefault the browser opens the dropped file
    event.preventDefault();
    this.isDraggingArchive.set(false);
    if (this.isImporting()) return;
    // one archive per import: the first dropped file
    const file = event.dataTransfer?.files[0];
    if (!file) return;
    this.selectArchive(file);
  }

  importArchive(): void {
    const file = this.archiveFile();
    if (!file || !this.canImport()) return;

    this.isImporting.set(true);
    this.importProblems.set([]);
    this.importErrorKey.set(null);

    this.chatbotService.importArchive(file).subscribe({
      next: (result) => {
        this.isImporting.set(false);
        switch (result.kind) {
          case 'created':
            this.importResult.set(result.response);
            break;
          case 'tooLarge':
            this.archiveTooLarge.set({
              size: this.formatFileSize(result.sizeBytes),
              limit: this.formatFileSize(result.limitBytes),
            });
            break;
          case 'rejected':
            this.importProblems.set(result.problems);
            break;
        }
      },
      error: (error) => {
        console.error('Error importing chatbot archive:', error);
        this.isImporting.set(false);
        this.importErrorKey.set('chatbotArchive.import.failed');
      },
    });
  }

  openImportedChatbot(): void {
    const result = this.importResult();
    if (!result) return;
    this.router.navigate(['/chatbots', result.chatbot_id]);
  }

  formatFileSize(bytes: number): string {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return Math.round((bytes / Math.pow(k, i)) * 100) / 100 + ' ' + sizes[i];
  }

  private selectArchive(file: File): void {
    this.importProblems.set([]);
    this.importErrorKey.set(null);
    this.archiveFile.set(file);
    // refused before upload; the server and the proxy refuse it too
    this.archiveTooLarge.set(
      file.size > IMPORT_MAX_ARCHIVE_BYTES
        ? {
            size: this.formatFileSize(file.size),
            limit: this.formatFileSize(IMPORT_MAX_ARCHIVE_BYTES),
          }
        : null
    );
  }

  private resetImport(): void {
    this.archiveFile.set(null);
    this.archiveTooLarge.set(null);
    this.importProblems.set([]);
    this.importErrorKey.set(null);
    this.importResult.set(null);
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
