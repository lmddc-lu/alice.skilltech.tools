import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { LocalizedDatePipe } from '../../../../core/localized-date.pipe';

// When a dynamic source (a Moodle connection or a web page) last refreshed
// its content. Projected content follows the date on the same line.
@Component({
  selector: 'app-last-refreshed',
  imports: [TranslatePipe, LocalizedDatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="clock-icon" aria-hidden="true"></span>
    <span>
      {{ 'library.lastRefreshed' | translate: {
        time: (at() | localizedDate: ('chatbots.lastUpdatedFormat' | translate))
      } }}
      <ng-content />
    </span>
  `,
  styles: `
    :host {
      display: inline-flex;
      align-items: flex-start;
      gap: 5px;
      font-size: 0.75rem;
      color: var(--gray-600);
    }

    .clock-icon {
      width: 13px;
      height: 13px;
      flex-shrink: 0;
      margin-top: 4px;
      background-color: var(--gray-500);
      mask: url('/icons/clock.svg') no-repeat center / contain;
      -webkit-mask: url('/icons/clock.svg') no-repeat center / contain;
    }
  `,
})
export class LastRefreshedComponent {
  at = input.required<string>();
}
