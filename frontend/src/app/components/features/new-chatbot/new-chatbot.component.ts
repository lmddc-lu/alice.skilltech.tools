import {
  Component,
  signal,
  computed,
  inject,
  ChangeDetectionStrategy,
} from '@angular/core';

import { Router } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { ConfirmDialogComponent } from '../../shared/components/confirm-dialog/confirm-dialog.component';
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
import {
  LocalizedSuggestions,
  LocalizedText,
  compactSuggestions,
  compactText,
} from '../../../core/interface-language';

export interface WizardData {
  name: string;
  description: string;

  chatbotType: 'assistant' | 'teacher' | 'studycompanion' | 'custom';
  customPersona: string;
  // per interface language; blank rows and languages are dropped on create
  promptSuggestions: LocalizedSuggestions;
  openingQuestion: LocalizedText;
  // one text for every language: edits are written to all of them
  welcomeSameForAll: boolean;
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
    ConfirmDialogComponent,
    TranslatePipe
],
})
export class NewChatbotComponent {
  private router = inject(Router);
  private chatbotService = inject(ChatbotService);

  currentStep = signal(1);
  isProcessing = signal(false);
  createFailed = signal(false);
  // asks before leaving the wizard with unsaved changes
  showLeaveConfirm = signal(false);
  // came from a pencil of the review: Next goes straight back to it
  returnToReview = signal(false);

  wizardData = signal<WizardData>({
    name: '',
    description: '',
    chatbotType: 'assistant',
    customPersona: '',
    promptSuggestions: {},
    openingQuestion: {},
    welcomeSameForAll: true,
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

  // Next was clicked with something missing on this step: errors show
  attempted = signal(false);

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

      default:
        return false;
    }
  });

  // Next is always clickable: with something missing, the step says what
  // instead of moving on.
  nextStep(): void {
    if (this.currentStep() >= this.visibleSteps().length) return;
    if (!this.canProceed()) {
      this.attempted.set(true);
      return;
    }
    this.attempted.set(false);
    if (this.returnToReview()) {
      // a fix made from the review: straight back to it
      this.returnToReview.set(false);
      this.currentStep.set(this.visibleSteps().length);
      return;
    }
    this.currentStep.update((step) => step + 1);
  }

  // The pencil of a review block: that step, then back to the review.
  editStep(step: number): void {
    this.attempted.set(false);
    this.returnToReview.set(true);
    this.currentStep.set(step);
  }

  previousStep(): void {
    this.attempted.set(false);
    if (this.currentStep() > 1) {
      this.currentStep.update((step) => step - 1);
    }
  }

  goToStep(step: number): void {
    this.attempted.set(false);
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
      this.showLeaveConfirm.set(true);
    } else {
      this.leaveToDashboard();
    }
  }

  leaveToDashboard(): void {
    this.showLeaveConfirm.set(false);
    this.router.navigate(['/chatbots']);
  }

  updateWizardData(partialData: Partial<WizardData>): void {
    this.wizardData.update((data) => ({ ...data, ...partialData }));
  }


  async submitChatbot(): Promise<void> {
    if (!this.canProceed() || this.isProcessing()) return;

    this.isProcessing.set(true);
    this.createFailed.set(false);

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

      // land on the edit panel's content sources, flashed, with a "created"
      // message: the chatbot starts empty and that is the next thing to do
      this.router.navigate(['/chatbots', created.id], {
        queryParams: { created: true },
        fragment: 'sources',
      });
    } catch (error) {
      console.error('Error creating chatbot:', error);
      this.createFailed.set(true);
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
      data.description.trim() !== '' ||
      Object.keys(compactText(data.openingQuestion)).length > 0 ||
      Object.values(data.promptSuggestions).some((list) => list.length > 0)
    );
  }
}
