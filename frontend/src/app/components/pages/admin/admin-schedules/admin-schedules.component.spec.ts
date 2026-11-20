import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';

import { environment } from '../../../../../environments/environment';
import { ScheduledChatbotsData } from '../../../../services/admin/admin.service';
import { AdminSchedulesComponent } from './admin-schedules.component';

const listUrl = `${environment.apiBaseUrl}/admin/schedules?inactive_days=30`;

const data: ScheduledChatbotsData = {
  inactive_days: 30,
  rows: [
    {
      chatbot: { id: 'bot-1', name: 'Tourism Academy' },
      owner: { id: 'user-1', email: 'owner@example.com', name: null },
      schedule: {
        enabled: true,
        frequency: 'weekly',
        day_of_week: 0,
        day_of_month: null,
        hour: 15,
        minute: 30,
      },
      chat_request_count: 4,
      last_chat_at: null,
      last_sync: null,
      inactive: true,
    },
  ],
};

describe('AdminSchedulesComponent', () => {
  let component: AdminSchedulesComponent;
  let fixture: ComponentFixture<AdminSchedulesComponent>;
  let http: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AdminSchedulesComponent],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
      ],
    }).compileComponents();

    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AdminSchedulesComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  it('disables a schedule after confirmation and reloads the list', () => {
    http.expectOne(listUrl).flush(data);
    fixture.detectChanges();
    expect(component.inactiveCount()).toBe(1);
    expect(fixture.nativeElement.textContent).toContain('Tourism Academy');

    component.pendingDisable.set(data.rows[0]);
    component.disableSchedule('bot-1');

    const del = http.expectOne(`${environment.apiBaseUrl}/admin/schedules/bot-1`);
    expect(del.request.method).toBe('DELETE');
    del.flush(null, { status: 204, statusText: 'No Content' });

    http.expectOne(listUrl).flush({ inactive_days: 30, rows: [] });
    expect(component.pendingDisable()).toBeNull();
    expect(component.disableFailed()).toBeFalse();
    expect(component.rows()).toEqual([]);
  });

  it('shows an error and keeps the row when disabling fails', () => {
    http.expectOne(listUrl).flush(data);

    component.disableSchedule('bot-1');
    http
      .expectOne(`${environment.apiBaseUrl}/admin/schedules/bot-1`)
      .flush('boom', { status: 500, statusText: 'Server Error' });

    expect(component.disableFailed()).toBeTrue();
    expect(component.disablingId()).toBeNull();
    expect(component.rows().length).toBe(1);
  });
});
