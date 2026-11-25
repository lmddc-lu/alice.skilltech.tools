import { ChangeDetectionStrategy, Component, computed, output } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { nowSignal } from '../../../../core/clock';

// How long the button stays disabled after it appears, so a failing server
// is not hammered by repeated clicks.
const RETRY_DELAY_MS = 5000;
const TICK_MS = 250;

// Retry button under a failed answer. It counts down from when it is shown,
// then lets the user ask for the answer again.
@Component({
  selector: 'app-retry-countdown',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button type="button" class="btn btn-secondary btn-sm" [disabled]="secondsLeft() > 0" (click)="retry.emit()">
      <img src="/icons/refresh2.svg" alt="" width="14" height="14" />
      @if (secondsLeft() > 0) {
      {{ 'chat.retryIn' | translate: { seconds: secondsLeft() } }}
      } @else {
      {{ 'chat.retry' | translate }}
      }
    </button>
  `,
  styles: `
    :host {
      display: block;
      // lines the button up with the notice above it
      padding-inline: 1rem;
    }

    .btn {
      gap: 0.375rem;
      font-variant-numeric: tabular-nums;
    }
  `,
})
export class RetryCountdownComponent {
  retry = output<void>();

  private readonly readyAt = Date.now() + RETRY_DELAY_MS;
  private readonly now = nowSignal(TICK_MS);

  secondsLeft = computed(() => Math.max(0, Math.ceil((this.readyAt - this.now()) / 1000)));
}
