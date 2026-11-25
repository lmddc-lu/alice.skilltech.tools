import { LocalizedSuggestions, LocalizedText } from '../core/interface-language';

export type ChatbotPersonaType = 'assistant' | 'teacher' | 'studycompanion' | 'custom';

export enum ChatbotStatus {
  READY = 'ready',
  PROCESSING = 'processing',
  ERROR = 'error',
}

// Mirrors api/app/models/enums.py:SyncErrorCode.
export type SyncErrorCode =
  | 'stalled'
  | 'cancelled'
  | 'failed'
  | 'partial_failure'
  | 'moodle_download_denied';

/** One chatbot of GET /chatbots. */
export interface ChatbotI {
  id: string;
  name: string;
  description: string | null;
  updated_at: string;
  status: ChatbotStatus;
  persona_type: ChatbotPersonaType;
  // custom avatar; null means the persona's bundled one
  avatar_url: string | null;
  // sources linked to the chatbot, by kind: files and texts, Moodle courses,
  // web pages
  file_count: number;
  course_count: number;
  url_count: number;
}

// Mirrors api/app/models/enums.py:JobFileErrorCode. null means unclassified; UI falls back to ingestion_error.
export type JobFileErrorCode =
  | 'empty_content'
  | 'download_failed'
  | 'processor_failed'
  | 'ingestion_failed'
  | 'ingestion_timeout'
  | 'unsupported_format';

// Mirrors api/app/models/enums.py:FileStatus.
export type FileStatus =
  | 'uploading'
  | 'uploaded'
  | 'processing'
  | 'processed'
  | 'error';

export interface ChatbotFile {
  id: string;
  filename: string;
  size: number;
  mime_type: string;
  upload_date: string;
  status: FileStatus;
  // True for free-text entries; drives the inline edit affordance.
  is_free_text: boolean;
  // null when the file has never been part of a job.
  ingestion_state: JobFileState | null;
  // Short user-facing error; verbose detail is admin-only.
  ingestion_error: string | null;
  ingestion_error_code: JobFileErrorCode | null;
}

export interface TextEntryDraft {
  title: string;
  content: string;
}

export interface TextEntryContentResponse {
  id: string;
  title: string;
  content: string;
}

export interface MoodleCourseInfo {
  course_id: string;
  course_name: string;
  shortname: string | null;
  description: string;
  category: string;
  course_url: string | null;
  moodle_domain: string;
  selection_key: string;
  total_sections: number;
  total_activities: number;
  datasource_id: string;
  datasource_name: string;
  metadata_synced: boolean;
  last_metadata_sync: string;
  total_files: number;
}

export interface MoodleCoursesData {
  chatbot_id: string;
  chatbot_name: string;
  knowledge_base_id: string;
  linked_moodle_datasources: string[];
  linked_courses: MoodleCourseInfo[];
  available_courses: MoodleCourseInfo[];
  total_linked: number;
  total_available: number;
  total_courses: number;
  message: string | null;
}

export interface MoodleActivityFile {
  id: string;
  filename: string;
  filesize: number;
  mimetype: string;
  selection_key: string;
  download_url: string;
}

export interface MoodleGlossaryEntry {
  id: string;
  concept: string;
}

export interface MoodleActivity {
  id: string;
  name: string;
  type: string;
  description: string;
  files: MoodleActivityFile[];
  entries: MoodleGlossaryEntry[];
  has_indexed_content: boolean;
}

export interface MoodleSection {
  id: string;
  name: string;
  section_number: number;
  summary: string;
  activities: MoodleActivity[];
  has_indexed_content: boolean;
}

export interface MoodleCourseStructure {
  course_id: string;
  course_name: string;
  sections: MoodleSection[];
}

// Mirrors api/app/models/enums.py:SourceTypeName.
export type DatasourceType = 'MOODLE' | 'NEXTCLOUD' | 'FILE' | 'URL';

// Owner-chosen look of the chat interface; null means the built-in default.
export interface ChatbotBranding {
  avatar_url: string | null;
  // #rrggbb hex
  accent_color: string | null;
  // #rrggbb hex, the chat header background
  header_color: string | null;
  header_logo_url: string | null;
}

export type ReindexFrequency = 'weekly' | 'monthly';

export interface ReindexSchedule {
  enabled: boolean;
  frequency: ReindexFrequency | null;
  // 0=Mon..6=Sun (APScheduler convention).
  day_of_week: number | null;
  // 1..28 (capped to avoid short-month edge cases).
  day_of_month: number | null;
  hour: number | null;
  minute: number;
}

/** Owner view of a chatbot: GET /chatbots/{id}/details. */
export interface ChatbotItem {
  id: string;
  name: string;
  description: string | null;
  persona_type: ChatbotPersonaType;
  // The owner's own prompt, used only when persona_type is 'custom'.
  custom_persona: string | null;
  updated_at: string;
  enabled: boolean;
  access_level: 'public' | 'private' | 'password';
  api_enabled: boolean;
  api_token: string;
  status: ChatbotStatus;
  // when the last sync completed; null until one does
  last_sync: string | null;
  last_sync_error: SyncErrorCode | null;
  // the index was built under another configuration; an explicit update rebuilds it
  index_upgrade_available: boolean;
  chatbot_url: string;
  datasource_types: DatasourceType[];
  prompt_suggestions: LocalizedSuggestions;
  // first message of every conversation, asked by the chatbot
  opening_question: LocalizedText;
  cite_sources: boolean;
  force_ocr: boolean;
  persist_session: boolean;
  pii_filter_enabled: boolean;
  branding: ChatbotBranding;
  reindex_schedule: ReindexSchedule;
  chat_request_count: number;
}

/** Body of PATCH /chatbots/{id}. Omitted fields are left unchanged. */
export interface ChatbotUpdate {
  name?: string;
  description?: string;
  persona_type?: ChatbotPersonaType;
  custom_persona?: string;
  password?: string | null;
  enabled?: boolean;
  access_level?: 'public' | 'private' | 'password';
  api_enabled?: boolean;
  // languages left out have none
  prompt_suggestions?: LocalizedSuggestions;
  // {} clears it
  opening_question?: LocalizedText;
  cite_sources?: boolean;
  force_ocr?: boolean;
  persist_session?: boolean;
  pii_filter_enabled?: boolean;
  accent_color?: string | null;
  header_color?: string | null;
}

export enum ChatbotAccessLevel {
  PUBLIC = 'public',
  PASSWORD = 'password',
  PRIVATE = 'private',
}

export interface FileParsedContent {
  file_name: string;
  total_chunks: number;
  content: string;
}

export interface JobProgress {
  current: number;
  total: number;
  percentage: number;
  message: string | null;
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
  error_code: JobFileErrorCode | null;
  created_at: string;
  updated_at: string;
}

export type JobPhase = 'waiting_metadata';

// Mirrors api/app/models/enums.py:JobStatus.
export type JobStatus =
  | 'pending'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'stalled';

/** Latest indexing job of a chatbot; null and empty when there is none. */
export interface JobStatusResponse {
  status: JobStatus | null;
  phase: JobPhase | null;
  progress: JobProgress | null;
  files: JobFile[];
  created_at: string | null;
  started_at: string | null;
}

export interface ChatbotInfoResponse {
  id: string;
  access_level: ChatbotAccessLevel;
  enabled: boolean;
  status: ChatbotStatus;
  // false until a source is linked: chat is refused
  has_content: boolean;
  // the current user owns the chatbot and can add its sources
  can_edit: boolean;
}

export interface ChatbotPublicInfo {
  id: string;
  name: string;
  description: string | null;
  status: ChatbotStatus;
  enabled: boolean;
  access_level: ChatbotAccessLevel;
  persona_type: ChatbotPersonaType;
  prompt_suggestions: LocalizedSuggestions;
  opening_question: LocalizedText;
  persist_session: boolean;
  branding: ChatbotBranding;
}