import {
  ChatbotRef,
  ErrorsData,
} from '../../../../services/admin/admin.service';

export type ErrorSource = 'chat' | 'job' | 'file';

// One row of the admin error timeline, whatever its source.
export interface TimelineEntry {
  source: ErrorSource;
  id: string;
  occurredAt: string;
  chatbot: ChatbotRef | null;
  // job type, file error code or chat error kind
  kind: string;
  message: string;
  detail: string | null;
  jobId: string | null;
}

// Merges the three error lists of the API into one timeline, newest first.
export function toTimeline(data: ErrorsData): TimelineEntry[] {
  const jobs: TimelineEntry[] = data.jobs.map((job) => ({
    source: 'job',
    id: job.job_id,
    occurredAt: job.occurred_at,
    chatbot: job.chatbot,
    kind: `${job.job_type} · ${job.status}`,
    message: job.error_message ?? job.status,
    detail: null,
    jobId: job.job_id,
  }));
  const files: TimelineEntry[] = data.files.map((file) => ({
    source: 'file',
    id: file.id,
    occurredAt: file.occurred_at,
    chatbot: file.chatbot,
    kind: file.error_code ?? 'unknown',
    message: `${file.filename}: ${file.error_message ?? ''}`,
    detail: file.error_detail,
    jobId: file.job_id,
  }));
  const chats: TimelineEntry[] = data.chats.map((chat) => ({
    source: 'chat',
    id: chat.id,
    occurredAt: chat.occurred_at,
    chatbot: chat.chatbot,
    kind: chat.error_kind,
    message: chat.message,
    detail: [
      chat.exception_type,
      chat.status_code === null ? null : `HTTP ${chat.status_code}`,
      chat.endpoint,
      `${(chat.duration_ms / 1000).toFixed(1)}s`,
    ]
      .filter((part) => part !== null)
      .join(' · '),
    jobId: null,
  }));
  return [...jobs, ...files, ...chats].sort((a, b) =>
    b.occurredAt.localeCompare(a.occurredAt)
  );
}
