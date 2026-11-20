import { ErrorsData } from '../../../../services/admin/admin.service';
import { toTimeline } from './error-timeline';

describe('toTimeline', () => {
  it('merges every source newest first', () => {
    const data: ErrorsData = {
      hours: 24,
      summary: {
        job_failures: 1,
        file_failures: 1,
        chat_errors: 1,
        file_failures_by_code: { timeout: 1 },
        chat_errors_by_kind: { timeout: 1 },
      },
      jobs: [
        {
          job_id: 'job-1',
          occurred_at: '2026-10-22T08:00:00+00:00',
          job_type: 'ingestion',
          status: 'failed',
          error_message: 'Pipeline down',
          knowledge_base_id: 'kb-1',
          chatbot: null,
        },
      ],
      files: [
        {
          id: 'file-1',
          job_id: 'job-1',
          occurred_at: '2026-10-22T07:59:00+00:00',
          filename: 'cours.pdf',
          error_code: 'timeout',
          error_message: 'Conversion timed out',
          error_detail: null,
          knowledge_base_id: 'kb-1',
          chatbot: null,
        },
      ],
      chats: [
        {
          id: 'chat-1',
          occurred_at: '2026-10-22T09:00:00+00:00',
          endpoint: 'chat',
          error_kind: 'timeout',
          status_code: 504,
          exception_type: 'ReadTimeout',
          message: 'Request to Hayhooks timed out',
          duration_ms: 90000,
          chatbot: { id: 'bot-1', name: 'Chimie' },
        },
      ],
    };

    const timeline = toTimeline(data);

    expect(timeline.map((e) => e.source)).toEqual(['chat', 'job', 'file']);
    expect(timeline[0].detail).toBe('ReadTimeout · HTTP 504 · chat · 90.0s');
    expect(timeline[2].jobId).toBe('job-1');
  });
});
