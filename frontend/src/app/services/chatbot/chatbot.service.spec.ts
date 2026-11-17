import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';

import {
  ChatbotExportStatus,
  ChatbotService,
  IMPORT_MAX_ARCHIVE_BYTES,
  ImportArchiveResult,
  ImportProblem,
  StartExportResult,
} from './chatbot.service';
import { environment } from '../../../environments/environment';

const BASE = `${environment.apiBaseUrl}/chatbots`;

describe('ChatbotService', () => {
  let service: ChatbotService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(ChatbotService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  describe('startExport', () => {
    it('posts to the export route and returns the job', () => {
      let result: StartExportResult | undefined;
      service.startExport('cb-1').subscribe((r) => (result = r));
      const req = http.expectOne(`${BASE}/cb-1/export`);
      expect(req.request.method).toBe('POST');
      req.flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });

      expect(result).toEqual({ kind: 'started', jobId: 'job-1' });
    });

    it('maps the refusals at the click to results', () => {
      let running: StartExportResult | undefined;
      service.startExport('cb-1').subscribe((r) => (running = r));
      http.expectOne(`${BASE}/cb-1/export`).flush(
        { detail: { code: 'export_already_running', job_id: 'job-0' } },
        { status: 409, statusText: 'Conflict' }
      );

      let blocked: StartExportResult | undefined;
      service.startExport('cb-1').subscribe((r) => (blocked = r));
      const course = {
        course_id: '43',
        course_name: 'Chemistry',
        reason: 'never_synced',
        last_error: 'MoodleAuthenticationError: invalid token',
        auth_error: true,
      };
      http.expectOne(`${BASE}/cb-1/export`).flush(
        { detail: { code: 'courses_never_synced', courses: [course] } },
        { status: 409, statusText: 'Conflict' }
      );

      let unpublished: StartExportResult | undefined;
      service.startExport('cb-1').subscribe((r) => (unpublished = r));
      http.expectOne(`${BASE}/cb-1/export`).flush(
        { detail: { code: 'export_publish_failed', job_id: 'job-2' } },
        { status: 503, statusText: 'Service Unavailable' }
      );

      expect(running).toEqual({ kind: 'alreadyRunning', jobId: 'job-0' });
      expect(blocked).toEqual({
        kind: 'coursesNeverSynced',
        courses: [jasmine.objectContaining({ course_id: '43', auth_error: true })],
      });
      expect(unpublished).toEqual({ kind: 'publishFailed', jobId: 'job-2' });
    });

    it('throws other errors', () => {
      let status: number | undefined;
      service.startExport('cb-1').subscribe({
        error: (e) => (status = e.status),
      });
      http
        .expectOne(`${BASE}/cb-1/export`)
        .flush({ detail: 'Forbidden' }, { status: 403, statusText: 'Forbidden' });

      expect(status).toBe(403);
    });
  });

  it('getLatestExport returns null when the chatbot has no export', () => {
    let latest: ChatbotExportStatus | null | undefined;
    service.getLatestExport('cb-1').subscribe((r) => (latest = r));
    http
      .expectOne(`${BASE}/cb-1/exports/latest`)
      .flush({ detail: 'Chatbot has no export' }, { status: 404, statusText: 'Not Found' });

    expect(latest).toBeNull();
  });

  it('exportDownloadUrl points at the download route', () => {
    expect(service.exportDownloadUrl('cb-1', 'job-1')).toBe(
      `${BASE}/cb-1/exports/job-1/download`
    );
  });

  describe('importArchive', () => {
    const file = new File([new Uint8Array(12)], 'bot.zip', {
      type: 'application/zip',
    });

    function importFile(): { result: () => ImportArchiveResult | undefined } {
      let result: ImportArchiveResult | undefined;
      service.importArchive(file).subscribe((r) => (result = r));
      return { result: () => result };
    }

    it('sends the archive as the multipart field "archive"', () => {
      const call = importFile();
      const req = http.expectOne(`${BASE}/import`);
      expect(req.request.method).toBe('POST');
      expect((req.request.body as FormData).get('archive')).toBe(file);
      req.flush(
        { chatbot_id: 'cb-9', report: { files_created: 3 } },
        { status: 201, statusText: 'Created' }
      );

      expect(call.result()).toEqual({
        kind: 'created',
        response: jasmine.objectContaining({ chatbot_id: 'cb-9' }),
      });
    });

    it('maps a bodiless 413 from the proxy to too large', () => {
      const call = importFile();
      http
        .expectOne(`${BASE}/import`)
        .flush('<html>413 Request Entity Too Large</html>', {
          status: 413,
          statusText: 'Request Entity Too Large',
        });

      expect(call.result()).toEqual({
        kind: 'tooLarge',
        sizeBytes: 12,
        limitBytes: IMPORT_MAX_ARCHIVE_BYTES,
      });
    });

    it('maps a 422 to its problems', () => {
      const call = importFile();
      const problems: ImportProblem[] = [
        { item: 'files/tool.exe', reason: 'unsupported_type', detail: '.exe' },
      ];
      http
        .expectOne(`${BASE}/import`)
        .flush({ detail: { problems } }, { status: 422, statusText: 'Unprocessable' });

      expect(call.result()).toEqual({ kind: 'rejected', problems });
    });
  });
});
