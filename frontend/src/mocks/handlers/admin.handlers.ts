import { http, HttpResponse } from 'msw';
import { environment } from '../../environments/environment';
import {
  IndexMigrationResult,
  IndexState,
  IndexStatusRow,
  Job,
  ScheduledChatbot,
} from '../../app/services/admin/admin.service';
import {
  mockDashboard,
  mockDesiredManifest,
  mockErrors,
  mockHealth,
  mockIndexRows,
  mockJobDetail,
  mockJobs,
  mockScheduledChatbots,
} from '../fixtures/admin.fixture';

const api = environment.apiBaseUrl;
const MAX_PER_MIGRATION = 10;

// Mutable copy so a migration shows its started job on the next refresh.
let indexRows: IndexStatusRow[] = mockIndexRows();
// Mutable copy so a cancelled job shows on the next refresh.
let jobs: Job[] = mockJobs.map((job) => ({ ...job }));
// Mutable copy so a disabled schedule disappears on the next refresh.
let scheduled: ScheduledChatbot[] = mockScheduledChatbots();

// Same rule and order as the API: no chat since the cutoff is inactive,
// inactive first, then oldest (or no) last chat first.
function withInactive(days: number): ScheduledChatbot[] {
  const cutoff = Date.now() - days * 24 * 3600 * 1000;
  const lastChat = (row: ScheduledChatbot) =>
    row.last_chat_at ? Date.parse(row.last_chat_at) : 0;
  return scheduled
    .map((row) => ({ ...row, inactive: lastChat(row) < cutoff }))
    .sort(
      (a, b) => Number(b.inactive) - Number(a.inactive) || lastChat(a) - lastChat(b)
    );
}

function countStates(rows: IndexStatusRow[]): Record<IndexState, number> {
  const counts: Record<IndexState, number> = {
    current: 0,
    outdated: 0,
    stale: 0,
    unknown: 0,
  };
  rows.forEach((row) => counts[row.state]++);
  return counts;
}

function migrateRow(id: string): IndexMigrationResult {
  const row = indexRows.find((r) => r.knowledge_base_id === id);
  if (!row) return { knowledge_base_id: id, outcome: 'not_found', error: null };
  if (row.state === 'current') {
    return { knowledge_base_id: id, outcome: 'already_current', error: null };
  }
  if (row.active_job_id) {
    return { knowledge_base_id: id, outcome: 'job_active', error: null };
  }
  indexRows = indexRows.map((r) =>
    r.knowledge_base_id === id
      ? { ...r, active_job_id: `job-${id}`, knowledge_base_status: 'processing' }
      : r
  );
  return { knowledge_base_id: id, outcome: 'started', error: null };
}

export const adminHandlers = [
  http.get(`${api}/admin/monitoring/health`, () => HttpResponse.json(mockHealth)),

  http.get(`${api}/admin/monitoring/dashboard`, () =>
    HttpResponse.json(mockDashboard)
  ),

  http.get(`${api}/admin/monitoring/jobs`, ({ request }) => {
    const url = new URL(request.url);
    const kbId = url.searchParams.get('knowledge_base_id');
    const status = url.searchParams.get('status');
    const limit = Number(url.searchParams.get('limit') ?? 50);
    return HttpResponse.json(
      jobs
        .filter((j) => kbId === null || j.knowledge_base_id === kbId)
        .filter((j) => status === null || j.status === status)
        .slice(0, limit)
    );
  }),

  http.get(`${api}/admin/monitoring/jobs/:id`, ({ params }) => {
    const job = jobs.find((j) => j.id === params['id']);
    if (!job) return HttpResponse.json({ detail: 'Job not found' }, { status: 404 });
    return HttpResponse.json(mockJobDetail(job));
  }),

  // like the API, the cancel also moves the job's knowledge base to error
  http.post(`${api}/admin/monitoring/jobs/:id/cancel`, ({ params }) => {
    const job = jobs.find((j) => j.id === params['id']);
    if (!job) return HttpResponse.json({ detail: 'Job not found' }, { status: 404 });
    if (job.status !== 'pending' && job.status !== 'running') {
      return HttpResponse.json(
        { detail: `Cannot cancel job with status: ${job.status}` },
        { status: 400 }
      );
    }
    jobs = jobs.map((j) =>
      j.id === job.id
        ? {
            ...j,
            status: 'cancelled',
            completed_at: new Date().toISOString(),
            error_message: 'Job cancelled by administrator',
          }
        : j
    );
    indexRows = indexRows.map((r) =>
      r.active_job_id === job.id
        ? { ...r, active_job_id: null, knowledge_base_status: 'error' }
        : r
    );
    return HttpResponse.json({
      message: 'Job cancelled successfully',
      job_id: job.id,
      status: 'cancelled',
    });
  }),

  http.get(`${api}/admin/index/status`, () =>
    HttpResponse.json({
      desired: mockDesiredManifest,
      counts: countStates(indexRows),
      active_ingestion_jobs: indexRows.filter((r) => r.active_job_id).length,
      max_per_migration: MAX_PER_MIGRATION,
      rows: indexRows,
    })
  ),

  http.post(`${api}/admin/index/migrate`, async ({ request }) => {
    const body = (await request.json()) as { knowledge_base_ids: string[] };
    return HttpResponse.json({
      results: body.knowledge_base_ids.map(migrateRow),
    });
  }),

  http.get(`${api}/admin/errors`, ({ request }) => {
    const hours = Number(new URL(request.url).searchParams.get('hours'));
    return HttpResponse.json(mockErrors(hours));
  }),

  http.get(`${api}/admin/schedules`, ({ request }) => {
    const days = Number(new URL(request.url).searchParams.get('inactive_days'));
    return HttpResponse.json({ inactive_days: days, rows: withInactive(days) });
  }),

  http.delete(`${api}/admin/schedules/:chatbotId`, ({ params }) => {
    scheduled = scheduled.filter((row) => row.chatbot.id !== params['chatbotId']);
    return new HttpResponse(null, { status: 204 });
  }),
];
