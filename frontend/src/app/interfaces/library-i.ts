export interface LinkedChatbotInfo {
  id: string;
  name: string;
}

// Chatbots synced after a Moodle connection or web page they use was
// refreshed from the library.
export interface LinkedChatbotsSync {
  chatbots_syncing: LinkedChatbotInfo[];
  sync_errors: string[];
}

export interface LibraryFile {
  id: string;
  filename: string;
  size: number;
  mime_type: string;
  upload_date: string;
  status: string;
  is_free_text: boolean;
  knowledge_only: boolean;
  linked_chatbots: LinkedChatbotInfo[];
}

export interface LibraryFilesResponse {
  files: LibraryFile[];
  total_files: number;
  storage_limit_bytes: number;
}

// Mirrors api/app/models/enums.py:LibraryUploadErrorCode.
export type LibraryUploadErrorCode = 'not_course_package' | 'storage_limit_reached';

export interface LibraryUploadFailure {
  filename: string;
  error: string;
  error_code: LibraryUploadErrorCode | null;
}

export interface LibraryUploadResponse {
  uploaded: LibraryFile[];
  failed: LibraryUploadFailure[];
}

export interface LibraryTextEntryUpdateResponse {
  id: string;
  title: string;
  content: string;
  chatbots_reindexed: number;
  reindex_errors: string[];
}

// mirrors UrlFetchStatus in api/app/models/enums.py
export type UrlFetchStatus = 'pending' | 'fetching' | 'ready' | 'failed';

// mirrors UrlPageFailureReason in api/app/models/enums.py
export type UrlFailureReason =
  | 'unreachable'
  | 'not_found'
  | 'blocked'
  | 'login_required'
  | 'nothing_extractable'
  | 'unsupported_content'
  | 'fetch_failed'
  | 'fetcher_unavailable';

export interface LibraryUrlPage {
  id: string;
  url: string;
  title: string | null;
  failure_reason: UrlFailureReason | null;
  failure_detail: string | null;
  // Content-Type of a usable page (text/html, application/pdf)
  content_type: string | null;
  char_count: number;
  excerpt: string | null;
  last_fetched_at: string;
  last_changed_at: string | null;
}

// extracted markdown of one fetched page, as the chatbot reads it
export interface LibraryUrlPageContent {
  id: string;
  url: string;
  content: string;
}

export interface LibraryUrl {
  id: string;
  url: string;
  display_name: string;
  added_at: string;
  linked_chatbots: LinkedChatbotInfo[];
  // 0 fetches the page alone; above 0 also follows the same-site links below
  // it, that many hops deep
  crawl_depth: number;
  max_pages: number;
  fetch_status: UrlFetchStatus;
  failure_reason: UrlFailureReason | null;
  failure_detail: string | null;
  title: string | null;
  last_fetched_at: string | null;
  last_changed_at: string | null;
  pages: LibraryUrlPage[];
}

// mirrors UrlLimits in api/app/services/url_sources.py: the user's crawl caps
// and page budgets, larger for admins. A single page counts 1 and a crawl its
// page limit, and every linked page is fetched again on each synchronization
export interface UrlLimits {
  max_crawl_depth: number;
  max_crawl_pages: number;
  chatbot_pages: number;
  library_pages: number;
  urls_per_add: number;
}

export interface LibraryUrlsResponse {
  urls: LibraryUrl[];
  total_urls: number;
  // page budget used by all entries, against limits.library_pages
  pages_used: number;
  limits: UrlLimits;
  // false when web pages are turned off on the server: nothing can be added
  // or fetched, the stored pages stay usable
  enabled: boolean;
}

// mirrors UrlRejectionReason in api/app/models/enums.py
export type UrlRejectionReason =
  | 'invalid_url'
  | 'too_long'
  | 'has_credentials'
  | 'not_https'
  | 'unresolvable'
  | 'private_address'
  | 'duplicate'
  | 'library_full';

// Codes of the 400 refusing new crawl settings that exceed a page budget.
// Mirror URL_CHATBOT_BUDGET_EXCEEDED and URL_LIBRARY_BUDGET_EXCEEDED in
// api/app/services/url_sources.py.
export const URL_CHATBOT_BUDGET_EXCEEDED = 'url_chatbot_budget_exceeded';
export const URL_LIBRARY_BUDGET_EXCEEDED = 'url_library_budget_exceeded';

export interface UrlBudgetRefusal {
  code: typeof URL_CHATBOT_BUDGET_EXCEEDED | typeof URL_LIBRARY_BUDGET_EXCEEDED;
  message: string;
  max: number;
  // names of the chatbots whose budget the settings exceed (chatbot code only)
  chatbots?: string[];
}

export interface RejectedLibraryUrl {
  url: string;
  reason: UrlRejectionReason;
  // technical cause, in English; shown as a tooltip
  detail: string;
}

export interface LibraryUrlsCreateResponse {
  added: LibraryUrl[];
  rejected: RejectedLibraryUrl[];
}

export interface MoodleConnection {
  id: string;
  name: string;
  domain: string;
  sync_status: string;
  last_sync: string | null;
  last_sync_error: string | null;
  course_count: number;
  linked_chatbots: LinkedChatbotInfo[];
}

export interface MoodleConnectionsResponse {
  connections: MoodleConnection[];
  total_connections: number;
}

export interface MoodleConnectionCreateResponse {
  connection: MoodleConnection;
  sync_started: boolean;
  sync_error: string | null;
}

export interface LibraryCourse {
  course_id: string;
  course_name: string;
  selection_key: string;
  total_sections: number;
  total_activities: number;
  total_files: number;
  metadata_synced: boolean;
  last_metadata_sync: string | null;
}

export interface LibraryCoursesResponse {
  datasource_id: string;
  courses: LibraryCourse[];
  total_courses: number;
}

// Detail payload of a 409 when deleting a library item still linked to chatbots.
export interface LinkedDeletionErrorDetail {
  message: string;
  linked_chatbots: string[];
  chatbot_count: number;
  suggestion: string;
}
