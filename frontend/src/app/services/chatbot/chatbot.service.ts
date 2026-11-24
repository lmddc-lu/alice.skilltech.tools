import { Injectable, inject } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Observable, catchError, map, of, throwError } from 'rxjs';
import {
  ChatbotI,
  ChatbotItem,
  ChatbotInfoResponse,
  ChatbotPublicInfo,
  ChatbotFile,
  ChatbotUpdate,
  FileParsedContent,
  JobStatusResponse,
  ReindexSchedule,
  TextEntryContentResponse,
} from '../../interfaces/chatbot-i';
import {
  UrlFailureReason,
  UrlFetchStatus,
} from '../../interfaces/library-i';
import { environment } from '../../../environments/environment';
import { LocalizedSuggestions, LocalizedText } from '../../core/interface-language';

export interface CreateChatbotData {
  name: string;
  description?: string;
  chatbotType: 'assistant' | 'teacher' | 'studycompanion' | 'custom';
  customPersona?: string;
  promptSuggestions: LocalizedSuggestions;
  openingQuestion: LocalizedText;
  citeSources?: boolean;
}

export interface ChatbotFilesResponse {
  chatbot_id: string;
  files: ChatbotFile[];
}

export interface ChatbotMoodleSourceLink {
  datasource_id: string;
  course_ids: string[];
}

export interface ChatbotSources {
  chatbot_id: string;
  file_ids: string[];
  moodle: ChatbotMoodleSourceLink[];
  url_ids: string[];
}

export interface ChatbotUrlPage {
  id: string;
  url: string;
  title: string | null;
  failure_reason: UrlFailureReason | null;
  ingestion_state: string | null;
  ingestion_error: string | null;
  ingestion_error_code: string | null;
}

export interface ChatbotUrlSource {
  id: string;
  url: string;
  display_name: string;
  title: string | null;
  // 0 for a single page, 1 or 2 for a crawl
  crawl_depth: number;
  fetch_status: UrlFetchStatus;
  failure_reason: UrlFailureReason | null;
  last_fetched_at: string | null;
  pages: ChatbotUrlPage[];
}

export interface ChatbotUrlSourcesResponse {
  chatbot_id: string;
  urls: ChatbotUrlSource[];
}

// complete desired links of a chatbot, every source family at once
export interface ChatbotSourcesUpdate {
  file_ids: string[];
  url_ids: string[];
  moodle: ChatbotMoodleSourceLink[];
}

export interface SourcesUpdateResponse {
  chatbot_id: string;
  file_ids: string[];
  url_ids: string[];
  moodle: ChatbotMoodleSourceLink[];
  // false when the links matched the saved ones: nothing was written
  changed: boolean;
  reindexing: boolean;
  reindex_error: string | null;
  index_cleared: boolean;
}

// Largest archive any Alice instance imports. Mirrors IMPORT_MAX_ARCHIVE_BYTES
// in the API's chatbot_archive_format.py, a format constant.
export const IMPORT_MAX_ARCHIVE_BYTES = 100 * 1024 * 1024;

export type ExportJobStatus =
  | 'pending'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'stalled';

export type ExportErrorCode =
  | 'missing_course_cache'
  | 'storage_error'
  | 'unexpected';

// the latest export of a chatbot
export interface ChatbotExportStatus {
  job_id: string;
  status: ExportJobStatus;
  progress_message: string | null;
  created_at: string;
  completed_at: string | null;
  // null until the job is completed
  size_bytes: number | null;
  // whether no Alice instance will import the archive; null until completed
  over_import_cap: boolean | null;
  archive_available: boolean;
  // when the archive is deleted; null when it is not available or kept with
  // no time limit
  expires_at: string | null;
  error_code: ExportErrorCode | null;
  error_message: string | null;
}

// a selected Moodle course that blocks an export
export interface ExportBlockedCourse {
  course_id: string;
  // null when the course is no longer in Moodle
  course_name: string | null;
  reason: 'never_synced' | 'not_in_moodle';
  last_error: string | null;
  // the Moodle token should be fixed, or the course unlinked
  auth_error: boolean;
}

export type StartExportResult =
  | { kind: 'started'; jobId: string }
  | { kind: 'alreadyRunning'; jobId: string }
  | { kind: 'coursesNeverSynced'; courses: ExportBlockedCourse[] }
  | { kind: 'publishFailed'; jobId: string };

export type ImportProblemReason =
  | 'not_a_zip'
  | 'too_many_entries'
  | 'unpacked_too_large'
  | 'unsafe_path'
  | 'duplicate_entry'
  | 'missing_manifest'
  | 'invalid_manifest'
  | 'unsupported_format'
  | 'newer_schema_version'
  | 'invalid_field'
  | 'missing_member'
  | 'unsupported_type'
  | 'file_too_large'
  | 'not_a_course_package'
  | 'invalid_image'
  | 'image_too_large'
  | 'invalid_url'
  | 'invalid_crawl_settings'
  | 'page_budget_exceeded'
  | 'storage_limit_exceeded'
  | 'urls_disabled';

// one reason an archive cannot be imported; item is chatbot.<field>, an
// archive path, a URL, "urls" for a page budget, or "files" for the
// library storage limit
export interface ImportProblem {
  item: string;
  reason: ImportProblemReason;
  detail: string | null;
}

export interface UrlCrawlSettings {
  crawl_depth: number;
  max_pages: number;
}

export interface UrlSettingsDifference {
  url: string;
  archive: UrlCrawlSettings;
  kept: UrlCrawlSettings;
}

export interface ChatbotImportReport {
  files_created: number;
  files_reused: string[];
  files_made_knowledge_only: string[];
  items_not_imported: number;
  urls_created: number;
  urls_reused_with_other_settings: UrlSettingsDifference[];
  schedule: 'imported' | 'dropped_no_url_sources' | 'none';
  source_timezone_differs: boolean;
  reindex_started: boolean;
  reindex_error: string | null;
}

export interface ChatbotImportResponse {
  chatbot_id: string;
  report: ChatbotImportReport;
}

export type ImportArchiveResult =
  | { kind: 'created'; response: ChatbotImportResponse }
  | { kind: 'tooLarge'; sizeBytes: number; limitBytes: number }
  | { kind: 'rejected'; problems: ImportProblem[] };

// the code of an archive error body, {"detail": {"code": ...}}
function archiveErrorCode(error: HttpErrorResponse): string | null {
  const detail = error.error?.detail;
  return typeof detail?.code === 'string' ? detail.code : null;
}

@Injectable({
  providedIn: 'root',
})
export class ChatbotService {
  private http = inject(HttpClient);
  private baseUrl = `${environment.apiBaseUrl}/chatbots`;

  getChatbots(): Observable<ChatbotI[]> {
    return this.http.get<ChatbotI[]>(this.baseUrl);
  }

  // Saves the dashboard order. chatbotIds must list every chatbot of the
  // user once, or the API answers 409.
  setChatbotOrder(chatbotIds: string[]): Observable<void> {
    return this.http.put<void>(`${this.baseUrl}/order`, {
      chatbot_ids: chatbotIds,
    });
  }

  getChatbotById(id: string): Observable<ChatbotItem> {
    return this.http.get<ChatbotItem>(`${this.baseUrl}/${id}/details`);
  }

  getChatbotInfo(id: string): Observable<ChatbotInfoResponse> {
    return this.http.get<ChatbotInfoResponse>(`${this.baseUrl}/${id}/info`);
  }

  accessChatbot(id: string, password?: string): Observable<ChatbotPublicInfo> {
    const body = password ? { password } : {};
    return this.http.post<ChatbotPublicInfo>(
      `${this.baseUrl}/${id}/access`,
      body
    );
  }
  createChatbot(data: CreateChatbotData): Observable<ChatbotItem> {
    return this.http.post<ChatbotItem>(this.baseUrl, {
      name: data.name,
      description: data.description || null,
      persona_type: data.chatbotType,
      custom_persona:
        data.chatbotType === 'custom' && data.customPersona
          ? data.customPersona
          : null,
      prompt_suggestions: data.promptSuggestions,
      opening_question: data.openingQuestion,
      cite_sources: data.citeSources ?? true,
    });
  }

  getSources(chatbotId: string): Observable<ChatbotSources> {
    return this.http.get<ChatbotSources>(
      `${this.baseUrl}/${chatbotId}/sources`
    );
  }

  // one request for every family, so a save starts at most one sync
  setSources(
    chatbotId: string,
    update: ChatbotSourcesUpdate
  ): Observable<SourcesUpdateResponse> {
    return this.http.put<SourcesUpdateResponse>(
      `${this.baseUrl}/${chatbotId}/sources`,
      update
    );
  }

  getUrlSources(chatbotId: string): Observable<ChatbotUrlSourcesResponse> {
    return this.http.get<ChatbotUrlSourcesResponse>(
      `${this.baseUrl}/${chatbotId}/sources/urls`
    );
  }

  getUrlPageParsedContent(
    chatbotId: string,
    urlId: string,
    pageId: string
  ): Observable<FileParsedContent> {
    return this.http.get<FileParsedContent>(
      `${this.baseUrl}/${chatbotId}/sources/urls/${urlId}/pages/${pageId}/parsed-content`
    );
  }

  updateChatbot(
    id: string,
    updates: ChatbotUpdate
  ): Observable<ChatbotItem> {
    return this.http.patch<ChatbotItem>(`${this.baseUrl}/${id}`, updates);
  }

  deleteChatbot(id: string): Observable<void> {
    return this.http.delete<void>(`${this.baseUrl}/${id}`);
  }

  rotateChatbotToken(id: string): Observable<ChatbotItem> {
    return this.http.post<ChatbotItem>(
      `${this.baseUrl}/${id}/rotate-token`,
      {}
    );
  }

  synchronizeChatbot(id: string): Observable<ChatbotItem> {
    return this.http.post<ChatbotItem>(`${this.baseUrl}/${id}/reindex`, {});
  }

  getReindexSchedule(id: string): Observable<ReindexSchedule> {
    return this.http.get<ReindexSchedule>(
      `${this.baseUrl}/${id}/reindex-schedule`
    );
  }

  setReindexSchedule(
    id: string,
    payload: ReindexSchedule
  ): Observable<ReindexSchedule> {
    return this.http.put<ReindexSchedule>(
      `${this.baseUrl}/${id}/reindex-schedule`,
      payload
    );
  }

  deleteReindexSchedule(id: string): Observable<ReindexSchedule> {
    return this.http.delete<ReindexSchedule>(
      `${this.baseUrl}/${id}/reindex-schedule`
    );
  }

  cancelIndexing(chatbotId: string): Observable<ChatbotItem> {
    return this.http.post<ChatbotItem>(
      `${this.baseUrl}/${chatbotId}/cancel-indexing`,
      {}
    );
  }

  getJobStatus(chatbotId: string): Observable<JobStatusResponse> {
    return this.http.get<JobStatusResponse>(`${this.baseUrl}/${chatbotId}/job-status`);
  }

  listFiles(chatbotId: string): Observable<ChatbotFilesResponse> {
    return this.http.get<ChatbotFilesResponse>(
      `${this.baseUrl}/${chatbotId}/files`
    );
  }

  getFileDownloadPath(chatbotId: string, fileId: string): string {
    return `${this.baseUrl}/${chatbotId}/files/${fileId}/download`;
  }

  getFileParsedContent(
    chatbotId: string,
    fileId: string
  ): Observable<FileParsedContent> {
    return this.http.get<FileParsedContent>(
      `${this.baseUrl}/${chatbotId}/files/${fileId}/parsed-content`
    );
  }

  getTextEntry(
    chatbotId: string,
    fileId: string
  ): Observable<TextEntryContentResponse> {
    return this.http.get<TextEntryContentResponse>(
      `${this.baseUrl}/${chatbotId}/files/${fileId}/text`
    );
  }

  uploadAvatar(chatbotId: string, file: File): Observable<ChatbotItem> {
    const formData = new FormData();
    formData.append('file', file);
    return this.http.post<ChatbotItem>(
      `${this.baseUrl}/${chatbotId}/avatar`,
      formData
    );
  }

  deleteAvatar(chatbotId: string): Observable<ChatbotItem> {
    return this.http.delete<ChatbotItem>(
      `${this.baseUrl}/${chatbotId}/avatar`
    );
  }

  uploadHeaderLogo(chatbotId: string, file: File): Observable<ChatbotItem> {
    const formData = new FormData();
    formData.append('file', file);
    return this.http.post<ChatbotItem>(
      `${this.baseUrl}/${chatbotId}/header-logo`,
      formData
    );
  }

  deleteHeaderLogo(chatbotId: string): Observable<ChatbotItem> {
    return this.http.delete<ChatbotItem>(
      `${this.baseUrl}/${chatbotId}/header-logo`
    );
  }

  // Refusals at the click come back as results; other errors are thrown.
  startExport(chatbotId: string): Observable<StartExportResult> {
    return this.http
      .post<{ job_id: string }>(`${this.baseUrl}/${chatbotId}/export`, {})
      .pipe(
        map((response): StartExportResult => ({
          kind: 'started',
          jobId: response.job_id,
        })),
        catchError((error: HttpErrorResponse) => {
          const code = archiveErrorCode(error);
          const detail = error.error?.detail;
          if (error.status === 409 && code === 'export_already_running') {
            return of<StartExportResult>({
              kind: 'alreadyRunning',
              jobId: detail.job_id,
            });
          }
          if (error.status === 409 && code === 'courses_never_synced') {
            return of<StartExportResult>({
              kind: 'coursesNeverSynced',
              courses: detail.courses,
            });
          }
          if (error.status === 503 && code === 'export_publish_failed') {
            return of<StartExportResult>({
              kind: 'publishFailed',
              jobId: detail.job_id,
            });
          }
          return throwError(() => error);
        })
      );
  }

  // null when the chatbot was never exported
  getLatestExport(chatbotId: string): Observable<ChatbotExportStatus | null> {
    return this.http
      .get<ChatbotExportStatus>(`${this.baseUrl}/${chatbotId}/exports/latest`)
      .pipe(
        catchError((error: HttpErrorResponse) =>
          error.status === 404 ? of(null) : throwError(() => error)
        )
      );
  }

  // a plain link: the browser streams the archive with the session cookie
  exportDownloadUrl(chatbotId: string, jobId: string): string {
    return `${this.baseUrl}/${chatbotId}/exports/${jobId}/download`;
  }

  // Refused archives come back as results; other errors are thrown. A 413
  // from the proxy in front of the API has no JSON body, so any 413 is
  // reported as too large, with the size of the picked file.
  importArchive(file: File): Observable<ImportArchiveResult> {
    const formData = new FormData();
    formData.append('archive', file);
    return this.http
      .post<ChatbotImportResponse>(`${this.baseUrl}/import`, formData)
      .pipe(
        map((response): ImportArchiveResult => ({ kind: 'created', response })),
        catchError((error: HttpErrorResponse) => {
          if (error.status === 413) {
            return of<ImportArchiveResult>({
              kind: 'tooLarge',
              sizeBytes: file.size,
              limitBytes: IMPORT_MAX_ARCHIVE_BYTES,
            });
          }
          const problems = error.error?.detail?.problems;
          if (error.status === 422 && Array.isArray(problems)) {
            return of<ImportArchiveResult>({ kind: 'rejected', problems });
          }
          return throwError(() => error);
        })
      );
  }
}
