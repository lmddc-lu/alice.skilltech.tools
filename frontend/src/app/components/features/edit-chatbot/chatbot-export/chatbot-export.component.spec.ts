import { ComponentFixture, TestBed } from '@angular/core/testing';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { Observable, of } from 'rxjs';

import { ChatbotExportComponent, archiveTimeLeft } from './chatbot-export.component';
import {
  ChatbotExportStatus,
  ChatbotService,
  StartExportResult,
} from '../../../../services/chatbot/chatbot.service';

const RUNNING: ChatbotExportStatus = {
  job_id: 'job-1',
  status: 'running',
  progress_message: 'Added 12 of 340 entries',
  created_at: '2026-10-30T14:00:00Z',
  completed_at: null,
  size_bytes: null,
  over_import_cap: null,
  archive_available: false,
  expires_at: null,
  error_code: null,
  error_message: null,
};

const DONE: ChatbotExportStatus = {
  ...RUNNING,
  status: 'completed',
  progress_message: null,
  completed_at: '2026-10-30T14:05:00Z',
  size_bytes: 5 * 1024 * 1024,
  over_import_cap: false,
  archive_available: true,
  expires_at: '2026-10-31T14:05:00Z',
};

describe('ChatbotExportComponent', () => {
  let fixture: ComponentFixture<ChatbotExportComponent>;
  let service: jasmine.SpyObj<ChatbotService>;

  function render(latest: ChatbotExportStatus | null): HTMLElement {
    service.getLatestExport.and.returnValue(of(latest));
    fixture = TestBed.createComponent(ChatbotExportComponent);
    fixture.componentRef.setInput('chatbotId', 'cb-1');
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function clickExport(result: Observable<StartExportResult>): HTMLElement {
    service.startExport.and.returnValue(result);
    const button = fixture.nativeElement.querySelector(
      '.export-actions button'
    ) as HTMLButtonElement;
    button.click();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  beforeEach(async () => {
    service = jasmine.createSpyObj<ChatbotService>('ChatbotService', [
      'getLatestExport',
      'startExport',
      'exportDownloadUrl',
    ]);
    service.exportDownloadUrl.and.returnValue('/api/v2/chatbots/cb-1/exports/job-1/download');
    await TestBed.configureTestingModule({
      imports: [ChatbotExportComponent],
      providers: [
        { provide: ChatbotService, useValue: service },
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
      ],
    }).compileComponents();
    // the expiry date format is a translation; untranslated, the key itself
    // would be read as a date format
    TestBed.inject(TranslateService).setTranslation('en', {
      chatbots: { lastUpdatedFormat: "dd MMM yyyy 'at' HH:mm" },
    });
  });

  afterEach(() => fixture.destroy());

  it('lists blocked courses with their reason and the token hint', () => {
    render(null);

    const element = clickExport(
      of({
        kind: 'coursesNeverSynced',
        courses: [
          {
            course_id: '43',
            course_name: 'Chemistry',
            reason: 'never_synced',
            last_error: 'MoodleAuthenticationError: invalid token',
            auth_error: true,
          },
          {
            course_id: '51',
            course_name: null,
            reason: 'not_in_moodle',
            last_error: null,
            auth_error: false,
          },
        ],
      })
    );

    const items = element.querySelectorAll('.inline-notice-error li');
    expect(items.length).toBe(2);
    expect(items[0].textContent).toContain('Chemistry');
    expect(items[0].textContent).toContain('chatbotArchive.blockReason.never_synced');
    expect(items[0].querySelector('.export-token-hint')).not.toBeNull();
    expect(items[1].textContent).toContain('chatbotArchive.export.unknownCourse');
    expect(items[1].textContent).toContain('chatbotArchive.blockReason.not_in_moodle');
    expect(items[1].querySelector('.export-token-hint')).toBeNull();
  });

  it('shows the running export when one is already running', () => {
    render(null);
    service.getLatestExport.and.returnValue(of(RUNNING));

    const element = clickExport(of({ kind: 'alreadyRunning', jobId: 'job-1' }));

    expect(element.textContent).toContain('Added 12 of 340 entries');
    const button = element.querySelector('.export-actions button') as HTMLButtonElement;
    expect(button.disabled).toBeTrue();
  });

  it('polls while an export runs', () => {
    jasmine.clock().install();
    try {
      const element = render(RUNNING);
      expect(element.querySelector('[role="status"]')?.textContent).toContain(
        'Added 12 of 340 entries'
      );

      service.getLatestExport.and.returnValue(of(DONE));
      jasmine.clock().tick(ChatbotExportComponent.POLL_INTERVAL_MS);
      fixture.detectChanges();

      expect(element.querySelector('a[download]')).not.toBeNull();
    } finally {
      jasmine.clock().uninstall();
    }
  });

  it('offers the download of a finished export', () => {
    const element = render(DONE);

    const link = element.querySelector('a[download]') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('/api/v2/chatbots/cb-1/exports/job-1/download');
    expect(element.textContent).toContain('chatbotArchive.export.ready');
    expect(element.querySelector('.inline-notice-warning')).toBeNull();
  });

  it('shows the archive as temporary with its time left', () => {
    jasmine.clock().install();
    try {
      jasmine.clock().mockDate(new Date('2026-10-30T14:05:00Z'));
      const element = render(DONE);

      expect(element.querySelector('.export-temporary-badge')).not.toBeNull();
      expect(element.querySelector('.export-expiry')?.textContent).toContain(
        'chatbotArchive.export.expiresInHours.other'
      );

      jasmine.clock().tick(24 * 60 * 60 * 1000);
      fixture.detectChanges();

      expect(element.querySelector('.export-expiry')?.textContent).toContain(
        'chatbotArchive.export.expiresSoon'
      );
    } finally {
      jasmine.clock().uninstall();
    }
  });

  it('shows no expiry for an archive kept with no time limit', () => {
    const element = render({ ...DONE, expires_at: null });

    expect(element.querySelector('a[download]')).not.toBeNull();
    expect(element.querySelector('.export-temporary-badge')).toBeNull();
    expect(element.querySelector('.export-expiry')).toBeNull();
  });

  it('warns when the archive is over the import cap', () => {
    const element = render({ ...DONE, over_import_cap: true });

    expect(element.querySelector('.inline-notice-warning')?.textContent).toContain(
      'chatbotArchive.export.overImportCap'
    );
  });

  it('reports a deleted archive', () => {
    const element = render({ ...DONE, archive_available: false });

    expect(element.querySelector('a[download]')).toBeNull();
    expect(element.textContent).toContain('chatbotArchive.errorCode.archive_deleted');
  });

  it('reports a failed export by its error code', () => {
    const element = render({
      ...RUNNING,
      status: 'failed',
      error_code: 'missing_course_cache',
      error_message: 'ExportCourseError: no manifest',
    });

    expect(element.textContent).toContain(
      'chatbotArchive.exportError.missing_course_cache'
    );
  });
});

describe('archiveTimeLeft', () => {
  it('counts the time left in whole hours, then minutes', () => {
    const expiresAt = '2026-10-31T14:00:00Z';
    const at = (iso: string) => archiveTimeLeft(expiresAt, Date.parse(iso));

    expect(at('2026-10-30T14:00:00Z')).toEqual({ unit: 'hours', count: 24 });
    expect(at('2026-10-31T12:30:00Z')).toEqual({ unit: 'hours', count: 1 });
    expect(at('2026-10-31T13:00:30Z')).toEqual({ unit: 'minutes', count: 59 });
    expect(at('2026-10-31T13:59:30Z')).toEqual({ unit: 'minutes', count: 1 });
    expect(at('2026-10-31T14:00:00Z')).toEqual({ unit: 'soon' });
  });
});
