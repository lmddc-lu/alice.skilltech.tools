import { ChatbotI, ChatbotItem, ChatbotStatus, ReindexSchedule } from '../../app/interfaces/chatbot-i';
import {
  ChatbotExportStatus,
  ChatbotImportReport,
  ExportBlockedCourse,
  ImportProblem,
} from '../../app/services/chatbot/chatbot.service';

const now = new Date().toISOString();

const mockReindexScheduleDisabled: ReindexSchedule = {
  enabled: false,
  frequency: null,
  day_of_week: null,
  day_of_month: null,
  hour: null,
  minute: 0,
};

export const mockChatbotReadyBasic: ChatbotItem = {
  id: 'cb-ready-1',
  name: 'Assistant Histoire 1ère',
  description: 'Chatbot d\'aide pour le cours d\'histoire contemporaine.',
  persona_type: 'teacher',
  custom_persona: null,
  updated_at: now,
  enabled: true,
  access_level: 'public',
  api_enabled: false,
  api_token: 'api-token-ready-1',
  status: ChatbotStatus.READY,
  last_sync: now,
  last_sync_error: null,
  index_upgrade_available: false,
  chatbot_url: 'https://example.com/chat/cb-ready-1',
  datasource_types: ['FILE'],
  opening_question: {
    fr: "Qu'as-tu retenu du dernier cours d'histoire ?",
    en: 'What do you remember from the last history lesson?',
  },
  prompt_suggestions: {
    en: ['Explain the French Revolution in 3 points'],
    fr: [
      'Explique la Révolution française en 3 points',
      'Quelle était la cause de la Première Guerre mondiale ?',
      'Qui était Napoléon ?',
    ],
  },
  cite_sources: true,
  force_ocr: false,
  persist_session: true,
  pii_filter_enabled: false,
  branding: { avatar_url: null, accent_color: null, header_color: null, header_logo_url: null },
  reindex_schedule: mockReindexScheduleDisabled,
  chat_request_count: 0,
};

export const mockChatbotProcessing: ChatbotItem = {
  id: 'cb-processing-1',
  name: 'Cours de Maths Terminale',
  description: 'Exercices corrigés et fiches de révision pour le bac.',
  persona_type: 'studycompanion',
  custom_persona: null,
  updated_at: now,
  enabled: true,
  access_level: 'private',
  api_enabled: false,
  api_token: 'api-token-processing-1',
  status: ChatbotStatus.PROCESSING,
  last_sync: null,
  last_sync_error: null,
  index_upgrade_available: false,
  chatbot_url: 'https://example.com/chat/cb-processing-1',
  datasource_types: ['FILE'],
  opening_question: {},
  prompt_suggestions: {},
  cite_sources: true,
  force_ocr: false,
  persist_session: true,
  pii_filter_enabled: false,
  branding: { avatar_url: null, accent_color: null, header_color: null, header_logo_url: null },
  reindex_schedule: mockReindexScheduleDisabled,
  chat_request_count: 0,
};

export const mockChatbotError: ChatbotItem = {
  id: 'cb-error-1',
  name: 'Sciences Éco',
  description: 'Notions clés de microéconomie pour la classe de 1ère.',
  persona_type: 'custom',
  custom_persona: 'Tu es un économiste pragmatique.',
  updated_at: now,
  enabled: true,
  access_level: 'password',
  api_enabled: true,
  api_token: 'api-token-error-1',
  status: ChatbotStatus.ERROR,
  last_sync: now,
  last_sync_error: 'moodle_download_denied',
  index_upgrade_available: false,
  chatbot_url: 'https://example.com/chat/cb-error-1',
  datasource_types: ['FILE'],
  opening_question: {},
  prompt_suggestions: { fr: ['Définition de l\'inflation ?'] },
  cite_sources: false,
  force_ocr: true,
  persist_session: false,
  pii_filter_enabled: false,
  branding: { avatar_url: null, accent_color: null, header_color: null, header_logo_url: null },
  reindex_schedule: mockReindexScheduleDisabled,
  chat_request_count: 0,
};

export const mockChatbots: ChatbotItem[] = [
  mockChatbotReadyBasic,
  mockChatbotProcessing,
  mockChatbotError,
];

export interface ChatbotSourceCounts {
  files: number;
  courses: number;
  urls: number;
}

export function toChatbotI(
  item: ChatbotItem,
  counts: ChatbotSourceCounts = { files: 0, courses: 0, urls: 0 }
): ChatbotI {
  return {
    id: item.id,
    name: item.name,
    description: item.description,
    updated_at: item.updated_at,
    status: item.status,
    persona_type: item.persona_type,
    avatar_url: item.branding.avatar_url,
    file_count: counts.files,
    course_count: counts.courses,
    url_count: counts.urls,
  };
}

// Export scenarios by chatbot: cb-error-1 is blocked by its Moodle courses
// and its last archive was deleted; cb-processing-1 exports over the import
// cap; any other chatbot exports normally.
export const mockExportBlockedChatbotId = mockChatbotError.id;
export const mockExportOverCapChatbotId = mockChatbotProcessing.id;

export const mockExportBlockedCourses: ExportBlockedCourse[] = [
  {
    course_id: '43',
    course_name: 'Chimie 2e',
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
];

export function mockDeletedExport(): ChatbotExportStatus {
  return {
    job_id: 'job-export-deleted',
    status: 'completed',
    progress_message: null,
    created_at: '2026-10-28T09:00:00Z',
    completed_at: '2026-10-28T09:04:00Z',
    size_bytes: 8 * 1024 * 1024,
    over_import_cap: false,
    archive_available: false,
    expires_at: null,
    error_code: null,
    error_message: null,
  };
}

// Import scenarios by file name: "invalid" is refused with problems,
// "too-large" gets the proxy's bodiless 413, anything else imports.
export const mockImportProblems: ImportProblem[] = [
  { item: 'files/outil.exe', reason: 'unsupported_type', detail: '.exe' },
  {
    item: 'http://exemple.lu/cours',
    reason: 'invalid_url',
    detail: 'not_https: Only https URLs are allowed',
  },
  {
    item: 'chatbot.custom_persona',
    reason: 'invalid_field',
    detail: 'String should have at most 40000 characters',
  },
];

export const mockImportReport: ChatbotImportReport = {
  files_created: 12,
  files_reused: ['Programme 2026.pdf'],
  files_made_knowledge_only: ['Corrigés examen.pdf'],
  items_not_imported: 2,
  urls_created: 1,
  urls_reused_with_other_settings: [
    {
      url: 'https://fr.wikipedia.org/wiki/Osmose',
      archive: { crawl_depth: 1, max_pages: 10 },
      kept: { crawl_depth: 0, max_pages: 1 },
    },
  ],
  schedule: 'imported',
  source_timezone_differs: false,
  reindex_started: true,
  reindex_error: null,
};
