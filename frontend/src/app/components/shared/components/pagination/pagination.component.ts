import { ChangeDetectionStrategy, Component, input, model } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';

// Previous / "n / N" / Next controls for a paged dashboard list, placed after
// the list's last item. The dashboard layout stretches the list down to the
// screen bottom whenever an <app-pagination> is present, so the controls sit
// at the bottom of the screen even on a short page. Render it only when there
// is more than one page.
@Component({
  selector: 'app-pagination',
  imports: [TranslatePipe],
  templateUrl: './pagination.component.html',
  styleUrl: './pagination.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PaginationComponent {
  // 1-based
  currentPage = model.required<number>();
  totalPages = input.required<number>();

  previousPage(): void {
    this.currentPage.update((page) => page - 1);
  }

  nextPage(): void {
    this.currentPage.update((page) => page + 1);
  }
}
