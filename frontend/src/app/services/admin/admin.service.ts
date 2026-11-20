import { Injectable, inject } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { ReindexSchedule } from '../../interfaces/chatbot-i';

export interface HealthStatus {
  rabbitmq_connected: boolean;
  database_connected: boolean;
  queues: QueueInfo[];
  active_jobs: number;
  failed_jobs_24h: number;
  avg_job_duration: number;
  overall_status: 'healthy' | 'degraded' | 'unhealthy';
}

export interface QueueInfo {
  name: string;
  messages_ready: number;
  messages_unacked: number;
  consumers: number;
  is_healthy: boolean;
  warning: string | null;
}

export interface JobStatistics {
  total: number;
  by_status: {
    pending: number;
    running: number;
    completed: number;
    failed: number;
    cancelled?: number;
  };
  by_type: {
    ingestion: number;
    metadata_sync: number;
    content_sync: number;
    // chatbot archive exports, counted once any exists
    export?: number;
  };
  avg_duration_seconds: number;
  success_rate: number;
}

export interface JobProgress {
  current: number;
  total: number;
  message: string;
  percentage: number;
}

export interface Job {
  id: string;
  job_type: 'ingestion' | 'metadata_sync' | 'content_sync' | 'export';
  status:
    | 'pending'
    | 'running'
    | 'completed'
    | 'failed'
    | 'cancelled'
    | 'stalled';
  user_id: string;
  datasource_id: string | null;
  knowledge_base_id: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  progress: JobProgress | null;
  error_message: string | null;
  duration_seconds: number | null;
}

export type JobFileState =
  | 'pending'
  | 'downloading'
  | 'downloaded'
  | 'ingesting'
  | 'ingested'
  | 'skipped'
  | 'failed';

export interface JobFile {
  id: string;
  external_file_id: string;
  filename: string;
  state: JobFileState;
  error_message: string | null;
  // Verbose converter-level error returned only by admin endpoints.
  error_detail: string | null;
  error_code: string | null;
  created_at: string;
  updated_at: string;
}

export interface JobDetail extends Job {
  input_params: Record<string, unknown> | null;
  result_summary: Record<string, unknown> | null;
  error_details: string | null;
  events: JobEvent[];
  files: JobFile[];
}

export interface JobEvent {
  id: string;
  event_type: string;
  old_status: string | null;
  new_status: string;
  message: string | null;
  created_at: string;
}

export interface JobFilters {
  job_type?: string;
  status?: string;
  user_id?: string;
  knowledge_base_id?: string;
  skip?: number;
  limit?: number;
}

export interface ChatbotRef {
  id: string;
  name: string;
}

export interface OwnerRef {
  id: string;
  email: string;
  name: string | null;
}

// See IndexState in the API: stale breaks queries, outdated only misses an
// upgrade, unknown has no recorded manifest.
export type IndexState = 'current' | 'outdated' | 'stale' | 'unknown';

export type IndexMigrationOutcome =
  | 'started'
  | 'not_found'
  | 'already_current'
  | 'job_active'
  | 'owner_not_found'
  | 'failed';

export interface IndexManifest {
  schema_version: number;
  embedding_model: string;
  embedding_dim: number;
  distance: string;
  sparse_model: string | null;
  sparse_bm25: { disable_stemmer: boolean; avg_len: number } | null;
  chunker_tokenizer: string;
  chunker_max_tokens: number;
}

export interface IndexStatusRow {
  knowledge_base_id: string;
  knowledge_base_name: string;
  knowledge_base_status: string;
  last_sync: string | null;
  last_sync_error: string | null;
  owner: OwnerRef | null;
  chatbots: ChatbotRef[];
  state: IndexState;
  built: IndexManifest | null;
  active_job_id: string | null;
  last_chat_at: string | null;
}

export interface IndexStatus {
  desired: IndexManifest;
  counts: Record<IndexState, number>;
  active_ingestion_jobs: number;
  max_per_migration: number;
  rows: IndexStatusRow[];
}

export interface IndexMigrationResult {
  knowledge_base_id: string;
  outcome: IndexMigrationOutcome;
  error: string | null;
}

export type ChatErrorKind =
  | 'timeout'
  | 'unavailable'
  | 'upstream_error'
  | 'internal';

export type ChatEndpoint = 'chat' | 'openai_compat' | 'room';

export interface ErrorSummary {
  job_failures: number;
  file_failures: number;
  chat_errors: number;
  file_failures_by_code: Record<string, number>;
  chat_errors_by_kind: Partial<Record<ChatErrorKind, number>>;
}

export interface JobError {
  job_id: string;
  occurred_at: string;
  job_type: string;
  status: string;
  error_message: string | null;
  knowledge_base_id: string | null;
  chatbot: ChatbotRef | null;
}

export interface FileError {
  id: string;
  job_id: string;
  occurred_at: string;
  filename: string;
  error_code: string | null;
  error_message: string | null;
  error_detail: string | null;
  knowledge_base_id: string | null;
  chatbot: ChatbotRef | null;
}

export interface ChatError {
  id: string;
  occurred_at: string;
  endpoint: ChatEndpoint;
  error_kind: ChatErrorKind;
  status_code: number | null;
  exception_type: string;
  message: string;
  duration_ms: number;
  chatbot: ChatbotRef | null;
}

export interface ErrorsData {
  hours: number;
  summary: ErrorSummary;
  jobs: JobError[];
  files: FileError[];
  chats: ChatError[];
}

export interface ScheduledChatbot {
  chatbot: ChatbotRef;
  owner: OwnerRef;
  schedule: ReindexSchedule;
  chat_request_count: number;
  // null when the last chat predates the field (2026-07-02) or never happened
  last_chat_at: string | null;
  // last sync of the chatbot's knowledge base, scheduled or manual
  last_sync: string | null;
  // no chat request within inactive_days
  inactive: boolean;
}

export interface ScheduledChatbotsData {
  inactive_days: number;
  // inactive first, then oldest last chat first
  rows: ScheduledChatbot[];
}

export interface DashboardData {
  stats: JobStatistics;
  active_jobs: Job[];
  recent_failures: Job[];
  time_range_hours: number;
}

@Injectable({
  providedIn: 'root',
})
export class AdminService {
  private http = inject(HttpClient);
  private baseUrl = `${environment.apiBaseUrl}/admin/monitoring`;
  private adminUrl = `${environment.apiBaseUrl}/admin`;

  getHealth(): Observable<HealthStatus> {
    return this.http.get<HealthStatus>(`${this.baseUrl}/health`);
  }

  getDashboard(hours = 24): Observable<DashboardData> {
    const params = new HttpParams().set('hours', hours.toString());
    return this.http.get<DashboardData>(`${this.baseUrl}/dashboard`, {
      params,
    });
  }

  getJobs(filters?: JobFilters): Observable<Job[]> {
    let params = new HttpParams();

    if (filters) {
      Object.entries(filters).forEach(([key, value]) => {
        if (value !== undefined && value !== null) {
          params = params.set(key, value.toString());
        }
      });
    }

    return this.http.get<Job[]>(`${this.baseUrl}/jobs`, { params });
  }

  getJobDetail(jobId: string): Observable<JobDetail> {
    return this.http.get<JobDetail>(`${this.baseUrl}/jobs/${jobId}`);
  }

  getStats(hours = 24): Observable<JobStatistics> {
    const params = new HttpParams().set('hours', hours.toString());
    return this.http.get<JobStatistics>(`${this.baseUrl}/stats`, { params });
  }

  cleanupOldJobs(days = 30): Observable<{
    message: string;
    deleted_count: number;
    retention_days: number;
  }> {
    const params = new HttpParams().set('days', days.toString());
    return this.http.post<{
      message: string;
      deleted_count: number;
      retention_days: number;
    }>(`${this.baseUrl}/cleanup`, {}, { params });
  }

  cancelJob(jobId: string): Observable<{
    message: string;
    job_id: string;
    status: string;
  }> {
    return this.http.post<{
      message: string;
      job_id: string;
      status: string;
    }>(`${this.baseUrl}/jobs/${jobId}/cancel`, {});
  }

  getIndexStatus(): Observable<IndexStatus> {
    return this.http.get<IndexStatus>(`${this.adminUrl}/index/status`);
  }

  migrateIndex(
    knowledgeBaseIds: string[]
  ): Observable<{ results: IndexMigrationResult[] }> {
    return this.http.post<{ results: IndexMigrationResult[] }>(
      `${this.adminUrl}/index/migrate`,
      { knowledge_base_ids: knowledgeBaseIds }
    );
  }

  getErrors(hours: number, limit: number): Observable<ErrorsData> {
    const params = new HttpParams()
      .set('hours', hours.toString())
      .set('limit', limit.toString());
    return this.http.get<ErrorsData>(`${this.adminUrl}/errors`, { params });
  }

  getScheduledChatbots(inactiveDays: number): Observable<ScheduledChatbotsData> {
    const params = new HttpParams().set('inactive_days', inactiveDays.toString());
    return this.http.get<ScheduledChatbotsData>(`${this.adminUrl}/schedules`, {
      params,
    });
  }

  // Turns off the chatbot's reindex schedule, whoever owns it.
  disableSchedule(chatbotId: string): Observable<void> {
    return this.http.delete<void>(`${this.adminUrl}/schedules/${chatbotId}`);
  }
}
