import { ChatbotI, ChatbotItem, ChatbotStatus } from '../../app/interfaces/chatbot-i';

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
  last_sync_error: null,
  chatbot_url: 'https://example.com/chat/cb-ready-1',
  datasource_types: ['FILE'],
  prompt_suggestions: [
    'Explique la Révolution française en 3 points',
    'Quelle était la cause de la Première Guerre mondiale ?',
    'Qui était Napoléon ?',
  ],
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
  last_sync_error: null,
  chatbot_url: 'https://example.com/chat/cb-processing-1',
  datasource_types: ['FILE'],
  prompt_suggestions: null,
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
  last_sync_error:
    'Token lacks download permission for course 34 (\'Sciences Éco\'): '
    + 'all 3 file(s) denied and no text content available',
  chatbot_url: 'https://example.com/chat/cb-error-1',
  datasource_types: ['FILE'],
  prompt_suggestions: ['Définition de l\'inflation ?'],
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
