import {
  DashboardData,
  ErrorsData,
  HealthStatus,
  IndexManifest,
  IndexStatusRow,
  Job,
  JobDetail,
  JobEvent,
  ScheduledChatbot,
} from '../../app/services/admin/admin.service';

const HOUR_MS = 3600 * 1000;

function hoursAgo(hours: number): string {
  return new Date(Date.now() - hours * HOUR_MS).toISOString();
}

export const mockDesiredManifest: IndexManifest = {
  schema_version: 4,
  embedding_model: 'BAAI/bge-m3',
  embedding_dim: 1024,
  distance: 'cosine',
  sparse_model: 'Qdrant/bm25',
  sparse_bm25: { disable_stemmer: true, avg_len: 256 },
  chunker_tokenizer: 'BAAI/bge-m3',
  chunker_max_tokens: 512,
};

const spladeManifest: IndexManifest = {
  ...mockDesiredManifest,
  sparse_model: 'prithivida/Splade_PP_en_v1',
  sparse_bm25: null,
};

const oldDenseManifest: IndexManifest = {
  ...mockDesiredManifest,
  schema_version: 3,
  embedding_model: 'intfloat/multilingual-e5-large',
  sparse_model: null,
  sparse_bm25: null,
};

const owner = { id: 'mock-user-1', email: 'wouhou@lmddc.lu', name: 'Best Designer' };

function row(
  id: string,
  chatbotName: string,
  state: IndexStatusRow['state'],
  built: IndexManifest | null,
  lastChatHoursAgo: number | null,
  activeJobId: string | null
): IndexStatusRow {
  return {
    knowledge_base_id: id,
    knowledge_base_name: `${chatbotName} KB`,
    knowledge_base_status: activeJobId ? 'processing' : 'ready',
    last_sync: hoursAgo(72),
    last_sync_error: null,
    owner,
    chatbots: [{ id: `bot-${id}`, name: chatbotName }],
    state,
    built,
    active_job_id: activeJobId,
    last_chat_at: lastChatHoursAgo === null ? null : hoursAgo(lastChatHoursAgo),
  };
}

export function mockIndexRows(): IndexStatusRow[] {
  return [
    row('kb-echt', 'echt', 'outdated', spladeManifest, 2, null),
    row('kb-chimie', 'Chimie 1ère', 'outdated', spladeManifest, 240, null),
    row('kb-histoire', 'Histoire', 'stale', oldDenseManifest, 900, null),
    row('kb-bio', 'Biologie', 'outdated', spladeManifest, null, 'job-running'),
    row('kb-legacy', 'Legacy bot', 'unknown', null, 2000, null),
    row('kb-math', 'Maths', 'current', mockDesiredManifest, 5, null),
  ];
}

export const mockHealth: HealthStatus = {
  rabbitmq_connected: true,
  database_connected: true,
  queues: [
    {
      name: 'ingestion_jobs',
      messages_ready: 2,
      messages_unacked: 1,
      consumers: 1,
      is_healthy: true,
      warning: null,
    },
  ],
  active_jobs: 1,
  failed_jobs_24h: 1,
  avg_job_duration: 84,
  overall_status: 'degraded',
};

export const mockJobs: Job[] = [
  {
    id: 'job-running',
    job_type: 'ingestion',
    status: 'running',
    user_id: 'mock-user-1',
    datasource_id: null,
    knowledge_base_id: 'kb-bio',
    created_at: hoursAgo(0.2),
    started_at: hoursAgo(0.2),
    completed_at: null,
    progress: { current: 4, total: 10, message: 'Indexing', percentage: 40 },
    error_message: null,
    duration_seconds: null,
  },
  {
    id: 'job-failed',
    job_type: 'ingestion',
    status: 'failed',
    user_id: 'mock-user-1',
    datasource_id: null,
    knowledge_base_id: 'kb-histoire',
    created_at: hoursAgo(3),
    started_at: hoursAgo(3),
    completed_at: hoursAgo(2.9),
    progress: { current: 3, total: 3, message: 'Failed', percentage: 100 },
    error_message: 'Knowledge base ingestion failed',
    duration_seconds: 360,
  },
  {
    id: 'job-done',
    job_type: 'content_sync',
    status: 'completed',
    user_id: 'mock-user-1',
    datasource_id: 'ds-1',
    knowledge_base_id: null,
    created_at: hoursAgo(5),
    started_at: hoursAgo(5),
    completed_at: hoursAgo(4.9),
    progress: { current: 12, total: 12, message: 'Done', percentage: 100 },
    error_message: null,
    duration_seconds: 95,
  },
];

function jobEvent(
  job: Job,
  index: number,
  eventType: string,
  oldStatus: string | null,
  newStatus: string,
  message: string | null,
  createdAt: string
): JobEvent {
  return {
    id: `${job.id}-event-${index}`,
    event_type: eventType,
    old_status: oldStatus,
    new_status: newStatus,
    message,
    created_at: createdAt,
  };
}

// The event log as the job repository writes it: `created`, then one
// `status_change` per transition.
export function mockJobDetail(job: Job): JobDetail {
  const events = [jobEvent(job, 0, 'created', null, 'pending', null, job.created_at)];
  if (job.started_at) {
    events.push(jobEvent(job, 1, 'status_change', 'pending', 'running', null, job.started_at));
  }
  if (job.completed_at) {
    events.push(
      jobEvent(
        job,
        2,
        'status_change',
        job.started_at ? 'running' : 'pending',
        job.status,
        job.error_message,
        job.completed_at
      )
    );
  }
  return {
    ...job,
    input_params: null,
    result_summary: null,
    error_details: null,
    events,
    files: [],
  };
}

export const mockDashboard: DashboardData = {
  stats: {
    total: 3,
    by_status: { pending: 0, running: 1, completed: 1, failed: 1 },
    by_type: { ingestion: 2, metadata_sync: 0, content_sync: 1 },
    avg_duration_seconds: 227,
    success_rate: 0.5,
  },
  active_jobs: mockJobs.filter((j) => j.status === 'running'),
  recent_failures: mockJobs.filter((j) => j.status === 'failed'),
  time_range_hours: 24,
};

export function mockErrors(hours: number): ErrorsData {
  return {
    hours,
    summary: {
      job_failures: 1,
      file_failures: 2,
      chat_errors: 3,
      file_failures_by_code: { conversion_timeout: 1, empty_content: 1 },
      chat_errors_by_kind: { timeout: 2, upstream_error: 1 },
    },
    jobs: [
      {
        job_id: 'job-failed',
        occurred_at: hoursAgo(2.9),
        job_type: 'ingestion',
        status: 'failed',
        error_message: 'Knowledge base ingestion failed',
        knowledge_base_id: 'kb-histoire',
        chatbot: { id: 'bot-kb-histoire', name: 'Histoire' },
      },
    ],
    files: [
      {
        id: 'file-1',
        job_id: 'job-failed',
        occurred_at: hoursAgo(2.95),
        filename: 'cours-chapitre-3.pdf',
        error_code: 'conversion_timeout',
        error_message: 'Conversion took too long',
        error_detail: 'docling-serve: document_timeout exceeded after 600s',
        knowledge_base_id: 'kb-histoire',
        chatbot: { id: 'bot-kb-histoire', name: 'Histoire' },
      },
      {
        id: 'file-2',
        job_id: 'job-failed',
        occurred_at: hoursAgo(2.96),
        filename: 'title-card.png',
        error_code: 'empty_content',
        error_message: 'No text found',
        error_detail: null,
        knowledge_base_id: 'kb-histoire',
        chatbot: { id: 'bot-kb-histoire', name: 'Histoire' },
      },
    ],
    chats: [
      {
        id: 'chat-1',
        occurred_at: hoursAgo(0.5),
        endpoint: 'chat',
        error_kind: 'timeout',
        status_code: 504,
        exception_type: 'ReadTimeout',
        message: 'Request to Hayhooks timed out (ReadTimeout: )',
        duration_ms: 90012,
        chatbot: { id: 'bot-kb-echt', name: 'echt' },
      },
      {
        id: 'chat-2',
        occurred_at: hoursAgo(1),
        endpoint: 'room',
        error_kind: 'timeout',
        status_code: 504,
        exception_type: 'ReadTimeout',
        message: 'Request to Hayhooks timed out (ReadTimeout: )',
        duration_ms: 90004,
        chatbot: { id: 'bot-kb-chimie', name: 'Chimie 1ère' },
      },
      {
        id: 'chat-3',
        occurred_at: hoursAgo(6),
        endpoint: 'openai_compat',
        error_kind: 'upstream_error',
        status_code: 500,
        exception_type: 'HTTPException',
        message: 'Hayhooks API error: {"detail":"Collection not found"}',
        duration_ms: 412,
        chatbot: { id: 'bot-kb-math', name: 'Maths' },
      },
    ],
  };
}

const DAY_MS = 24 * HOUR_MS;

// Scheduled chatbots; inactive is computed per request by the handler.
export function mockScheduledChatbots(): ScheduledChatbot[] {
  const owner = { id: 'user-1', email: 'teacher@example.com', name: 'Marie Teacher' };
  return [
    {
      chatbot: { id: 'bot-kb-histoire', name: 'Histoire' },
      owner,
      schedule: {
        enabled: true,
        frequency: 'weekly',
        day_of_week: 0,
        day_of_month: null,
        hour: 3,
        minute: 0,
      },
      chat_request_count: 118,
      last_chat_at: new Date(Date.now() - 2 * DAY_MS).toISOString(),
      last_sync: new Date(Date.now() - 3 * DAY_MS).toISOString(),
      inactive: false,
    },
    {
      chatbot: { id: 'bot-kb-math', name: 'Maths' },
      owner: { id: 'user-2', email: 'prof@example.com', name: null },
      schedule: {
        enabled: true,
        frequency: 'monthly',
        day_of_week: null,
        day_of_month: 1,
        hour: 22,
        minute: 30,
      },
      chat_request_count: 12,
      last_chat_at: new Date(Date.now() - 75 * DAY_MS).toISOString(),
      last_sync: new Date(Date.now() - 19 * DAY_MS).toISOString(),
      inactive: false,
    },
    {
      chatbot: { id: 'bot-tourism', name: 'Tourism Academy' },
      owner,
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
      inactive: false,
    },
  ];
}
