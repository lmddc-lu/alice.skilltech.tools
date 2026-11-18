import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  inject,
  signal,
} from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { QRCodeComponent } from 'angularx-qrcode';
import { SessionService } from '../../../../services/sessions/session.service';
import { SupervisedSessionDetail } from '../../../../interfaces/session-i';
import { entryUrl } from '../session-format';

// Printable hand-out with the join link and the code to type: one tile per
// room in named sessions, one tile for the whole class in open sessions. The
// QR code opens the join page with the code filled in.
// The dashboard chrome is hidden by the print stylesheet.
@Component({
  selector: 'app-session-print',
  imports: [TranslatePipe, QRCodeComponent, RouterLink],
  template: `
    <div class="session-print">
      @if (session(); as s) {
      <div class="session-print-toolbar">
        <a class="btn btn-secondary" [routerLink]="['/sessions', s.id]">{{ 'sessions.print.back' | translate }}</a>
        <h1>{{ s.title }}</h1>
        <button class="btn btn-primary" type="button" (click)="print()">{{ 'sessions.print.button' | translate }}</button>
      </div>
      <div class="print-tiles">
        @if (s.access_code; as code) {
        <section class="print-tile">
          <p class="print-tile-session">{{ s.chatbot_name }}</p>
          <h2>{{ s.title }}</h2>
          <qrcode [qrdata]="entryUrl(s.join_url, code)" [width]="160" [errorCorrectionLevel]="'M'"></qrcode>
          <p class="print-tile-hint">{{ 'sessions.print.scanToJoinSession' | translate }}</p>
          <code class="print-tile-url">{{ s.join_url }}</code>
          <p class="print-tile-code">{{ 'sessions.print.code' | translate }} <strong>{{ code }}</strong></p>
        </section>
        } @else {
        @for (room of s.rooms; track room.id) {
        @if (room.access_code; as code) {
        <section class="print-tile">
          <p class="print-tile-session">{{ s.title }} · {{ s.chatbot_name }}</p>
          <h2>{{ room.name || ('sessions.room.unnamed' | translate : { n: room.position }) }}</h2>
          <qrcode [qrdata]="entryUrl(s.join_url, code)" [width]="160" [errorCorrectionLevel]="'M'"></qrcode>
          <p class="print-tile-hint">{{ 'sessions.print.scanToJoin' | translate }}</p>
          <code class="print-tile-url">{{ s.join_url }}</code>
          <p class="print-tile-code">{{ 'sessions.print.code' | translate }} <strong>{{ code }}</strong></p>
        </section>
        }
        }
        }
      </div>
      } @else if (error()) {
      <p class="form-error" role="alert">{{ error() | translate }}</p>
      } @else {
      <div class="loading-container"><div class="loading-spinner"></div></div>
      }
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SessionPrintComponent implements OnInit {
  private route = inject(ActivatedRoute);
  private sessionService = inject(SessionService);

  session = signal<SupervisedSessionDetail | null>(null);
  error = signal<string | null>(null);
  entryUrl = entryUrl;

  ngOnInit(): void {
    const id = this.route.snapshot.paramMap.get('id');
    if (!id) {
      this.error.set('sessions.errors.loadFailed');
      return;
    }
    this.sessionService.get(id).subscribe({
      next: (session) => this.session.set(session),
      error: (err) => {
        console.error('Error loading session:', err);
        this.error.set('sessions.errors.loadFailed');
      },
    });
  }

  print(): void {
    window.print();
  }
}
