import {
  ChangeDetectionStrategy,
  Component,
  computed,
  input,
  output,
} from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { ConfirmDialogComponent } from '../confirm-dialog/confirm-dialog.component';

// An action waiting for the user to confirm the chatbot update it starts.
export interface PendingReindex {
  chatbotNames: string[];
  run: () => void;
}

// Asks before an action that updates chatbots, since the update reads the
// files again and can take a long time.
@Component({
  selector: 'app-reindex-confirm-dialog',
  imports: [ConfirmDialogComponent, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <app-confirm-dialog
      [title]="'reindexConfirm.title' | translate"
      [message]="'reindexConfirm.body' | translate"
      [cancelLabel]="'reindexConfirm.cancel' | translate"
      [confirmLabel]="'reindexConfirm.confirm' | translate"
      confirmClass="btn-primary"
      (confirmed)="confirmed.emit()"
      (cancelled)="cancelled.emit()"
    >
      @if (showChatbots()) {
      <p class="chatbots">
        {{ 'reindexConfirm.chatbots' | translate: { names: names() } }}
      </p>
      }
    </app-confirm-dialog>
  `,
  styles: `
    .chatbots {
      margin: 0;
      font-size: 0.85rem;
      line-height: 1.5;
      color: var(--gray-600);
    }
  `,
})
export class ReindexConfirmDialogComponent {
  // chatbots the action updates
  chatbotNames = input.required<string[]>();
  // off where the only chatbot updated is the one on screen (its editor)
  showChatbots = input(true);

  confirmed = output<void>();
  cancelled = output<void>();

  names = computed(() => this.chatbotNames().join(', '));
}
