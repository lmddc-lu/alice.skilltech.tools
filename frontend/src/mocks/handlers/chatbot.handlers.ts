import { http, HttpResponse } from 'msw';
import { environment } from '../../environments/environment';
import { mockStore, MockChatbotState } from '../store/mock-store';
import { toChatbotI } from '../fixtures/chatbots.fixture';
import {
  ChatbotFile,
  ChatbotItem,
  ChatbotPersonaType,
  ChatbotStatus,
  ChatbotUpdate,
  JobFileState,
  ReindexSchedule,
} from '../../app/interfaces/chatbot-i';

const api = environment.apiBaseUrl;
const base = `${api}/chatbots`;
// Password accepted by the password-protected mock chatbots.
const MOCK_CHATBOT_PASSWORD = 'demo1234';

function uid(prefix: string): string {
  return `${prefix}-${Math.random().toString(36).slice(2, 8)}-${Date.now().toString(36)}`;
}

// a library file freshly linked to a chatbot, waiting for ingestion
function fileFromLibrary(file: LibraryFile): ChatbotFile {
  return {
    id: file.id,
    filename: file.filename,
    size: file.size,
    mime_type: file.mime_type,
    upload_date: file.upload_date,
    status: 'uploaded',
    is_free_text: file.is_free_text,
    ingestion_state: 'pending' as JobFileState,
    ingestion_error: null,
    ingestion_error_code: null,
  };
}

function newChatbot(
  name: string,
  description: string | null,
  personaType: ChatbotPersonaType,
  customPersona: string | null,
  citeSources: boolean,
  forceOcr: boolean,
  promptSuggestions: string[] | null,
  datasourceTypes: ('FILE' | 'MOODLE')[]
): ChatbotItem {
  const id = uid('cb');
  return {
    id,
    name,
    description,
    persona_type: personaType,
    custom_persona: customPersona,
    updated_at: new Date().toISOString(),
    enabled: true,
    access_level: 'public',
    api_enabled: false,
    api_token: `api-token-${id}`,
    status: ChatbotStatus.PROCESSING,
    last_sync: null,
    last_sync_error: null,
    chatbot_url: `https://example.com/chat/${id}`,
    datasource_types: datasourceTypes,
    prompt_suggestions: promptSuggestions,
    cite_sources: citeSources,
    force_ocr: forceOcr,
    persist_session: false,
    pii_filter_enabled: false,
    branding: { avatar_url: null, accent_color: null, header_color: null, header_logo_url: null },
    reindex_schedule: {
      enabled: false,
      frequency: null,
      day_of_week: null,
      day_of_month: null,
      hour: null,
      minute: 0,
    },
    chat_request_count: 0,
  };
}

async function buildStateFromFormData(
  request: Request,
  datasourceTypes: ('FILE' | 'MOODLE')[]
): Promise<MockChatbotState> {
  const formData = await request.formData();
  const name = (formData.get('name') as string) ?? 'Nouveau chatbot';
  const description = (formData.get('description') as string) || null;
  const personaType =
    ((formData.get('persona_type') as string) as 'assistant' | 'teacher' | 'studycompanion' | 'custom') ||
    'assistant';
  const persona = (formData.get('persona') as string) || null;
  const citeSources = (formData.get('cite_sources') as string) === 'true';
  const forceOcr = (formData.get('force_ocr') as string) === 'true';
  const rawSuggestions = formData.get('prompt_suggestions') as string | null;
  const promptSuggestions = rawSuggestions
    ? (JSON.parse(rawSuggestions) as string[])
    : null;
  const rawEntries = formData.get('text_entries') as string | null;
  const textEntries = rawEntries
    ? (JSON.parse(rawEntries) as { title: string; content: string }[])
    : [];

  const uploaded = formData.getAll('files').filter((x): x is File => x instanceof File);
  const files: ChatbotFile[] = [
    ...uploaded.map((f) => fileFromUpload(f)),
    ...textEntries.map((t) => fileFromTextEntry(t.title)),
  ];

  const chatbot = newChatbot(
    name,
    description,
    personaType,
    persona,
    citeSources,
    forceOcr,
    promptSuggestions,
    datasourceTypes
  );

  const state: MockChatbotState = {
    chatbot,
    files,
    jobFiles: files.map((f) => ({
      id: `job-${f.id}`,
      external_file_id: f.id,
      filename: f.filename,
      state: 'pending' as JobFileState,
      error_message: null,
      error_code: null,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    })),
    jobProgress: { current: 0, total: files.length },
  };

  textEntries.forEach((entry, idx) => {
    const freeTextFile = files[uploaded.length + idx];
    if (freeTextFile) {
      mockStore.setTextEntry(freeTextFile.id, {
        id: freeTextFile.id,
        title: entry.title,
        content: entry.content,
      });
    }
  });

  return state;
}

export const chatbotHandlers = [
  http.get(base, () => {
    // the mock keeps one shared source selection for every chatbot
    const counts = {
      files: chatbotSourcesState.file_ids.length,
      courses: chatbotSourcesState.moodle.reduce(
        (sum, link) => sum + link.course_ids.length,
        0
      ),
      urls: chatbotSourcesState.url_ids.length,
    };
    const items = mockStore
      .listChatbots()
      .map((item) => toChatbotI(item, counts));
    return HttpResponse.json(items);
  }),

  http.get(`${base}/:id/details`, ({ params }) => {
    const chatbot = mockStore.getChatbot(params['id'] as string);
    if (!chatbot) return new HttpResponse(null, { status: 404 });
    return HttpResponse.json(chatbot);
  }),

  http.get(`${base}/:id/info`, ({ params }) => {
    const chatbot = mockStore.getChatbot(params['id'] as string);
    if (!chatbot) return new HttpResponse(null, { status: 404 });
    return HttpResponse.json({
      id: chatbot.id,
      name: chatbot.name,
      description: chatbot.description,
      status: chatbot.status,
      enabled: chatbot.enabled,
      access_level: chatbot.access_level,
      persona_type: chatbot.persona_type,
      prompt_suggestions: chatbot.prompt_suggestions,
    });
  }),

  http.get(`${base}/:id`, ({ params }) => {
    const chatbot = mockStore.getChatbot(params['id'] as string);
    if (!chatbot) return new HttpResponse(null, { status: 404 });
    return HttpResponse.json({
      id: chatbot.id,
      name: chatbot.name,
      description: chatbot.description,
      status: chatbot.status,
      enabled: chatbot.enabled,
      access_level: chatbot.access_level,
      personaType: chatbot.personaType,
      prompt_suggestions: chatbot.prompt_suggestions,
    });
  }),

  http.post(`${base}/:id/access`, async ({ params, request }) => {
    const chatbot = mockStore.getChatbot(params['id'] as string);
    if (!chatbot) return new HttpResponse(null, { status: 404 });
    const body = (await request.json().catch(() => ({}))) as { password?: string };
    if (chatbot.access_level === 'password' && body.password !== chatbot.password) {
      return new HttpResponse(JSON.stringify({ detail: 'Invalid password' }), {
        status: 403,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return HttpResponse.json({
      id: chatbot.id,
      name: chatbot.name,
      description: chatbot.description,
      status: chatbot.status,
      enabled: chatbot.enabled,
      access_level: chatbot.access_level,
      persona_type: chatbot.persona_type,
      prompt_suggestions: chatbot.prompt_suggestions,
      avatar_url: chatbot.avatar_url,
      persist_session: chatbot.persist_session,
      branding: chatbot.branding,
    });
  }),

  http.post(base, async ({ request }) => {
    const body = (await request.json()) as Partial<ChatbotItem>;
    const chatbot = newChatbot(
      body.name ?? 'Nouveau chatbot',
      body.description ?? null,
      body.persona_type ?? 'assistant',
      body.custom_persona ?? null,
      body.cite_sources ?? true,
      body.force_ocr ?? false,
      body.prompt_suggestions ?? null,
      ['FILE']
    );
    chatbot.status = ChatbotStatus.READY;
    mockStore.addChatbot({
      chatbot,
      files: [],
      jobFiles: [],
      jobProgress: { current: 0, total: 0 },
    });
    return HttpResponse.json(chatbot);
  }),

  http.post(`${base}/:id/reindex`, ({ params }) => {
    const id = params['id'] as string;
    if (!mockStore.getChatbot(id)) return new HttpResponse(null, { status: 404 });
    mockStore.beginReindex(id);
    return HttpResponse.json(mockStore.getChatbot(id));
  }),

  http.post(`${base}/:id/cancel-indexing`, ({ params }) => {
    const id = params['id'] as string;
    const chatbot = mockStore.getChatbot(id);
    if (!chatbot) return new HttpResponse(null, { status: 404 });
    mockStore.cancelReindex(id);
    return HttpResponse.json(mockStore.getChatbot(id));
  }),

  http.post(`${base}/:id/rotate-token`, ({ params }) => {
    const id = params['id'] as string;
    const updated = mockStore.updateChatbot(id, {
      api_token: crypto.randomUUID().replaceAll('-', ''),
    });
    if (!updated) return new HttpResponse(null, { status: 404 });
    return HttpResponse.json(updated);
  }),

  // like the API, enabling keeps only the day field of the chosen frequency
  // and disabling keeps the saved fields
  http.put(`${base}/:id/reindex-schedule`, async ({ params, request }) => {
    const id = params['id'] as string;
    const chatbot = mockStore.getChatbot(id);
    if (!chatbot) return new HttpResponse(null, { status: 404 });
    const body = (await request.json()) as ReindexSchedule;
    const schedule: ReindexSchedule = body.enabled
      ? {
          ...body,
          day_of_week: body.frequency === 'weekly' ? body.day_of_week : null,
          day_of_month: body.frequency === 'monthly' ? body.day_of_month : null,
        }
      : { ...chatbot.reindex_schedule, enabled: false };
    mockStore.updateChatbot(id, { reindex_schedule: schedule });
    return HttpResponse.json(schedule);
  }),

  http.patch(`${base}/:id`, async ({ params, request }) => {
    const patch = (await request.json()) as Record<string, unknown>;
    const updated = mockStore.updateChatbot(params['id'] as string, patch as Partial<ChatbotItem>);
    if (!updated) return new HttpResponse(null, { status: 404 });
    return HttpResponse.json(updated);
  }),

  http.delete(`${base}/:id`, ({ params }) => {
    mockStore.deleteChatbot(params['id'] as string);
    return new HttpResponse(null, { status: 204 });
  }),

  http.get(`${base}/:id/files`, ({ params }) => {
    const id = params['id'] as string;
    return HttpResponse.json({ chatbot_id: id, files: mockStore.getFiles(id) });
  }),

  http.get(`${base}/:id/job-status`, ({ params }) => {
    return HttpResponse.json(mockStore.getJobStatus(params['id'] as string));
  }),

  http.get(`${base}/:id/files/:fileId/parsed-content`, ({ params }) => {
    const files = mockStore.getFiles(params['id'] as string);
    const file = files.find((f) => f.id === params['fileId']);
    if (!file) return new HttpResponse(null, { status: 404 });
    return HttpResponse.json({
      file_name: file.filename,
      total_chunks: 3,
      content: `# ${file.filename}\n\nContenu analysé de démonstration.\n\n## Extrait\n\nCe document couvre les principales notions du chapitre. Lorem ipsum dolor sit amet, consectetur adipiscing elit.\n\n- Point clé 1\n- Point clé 2\n- Point clé 3\n`,
    });
  }),

  http.get(`${base}/:id/files/:fileId/text`, ({ params }) => {
    const entry = mockStore.getTextEntry(
      params['id'] as string,
      params['fileId'] as string
    );
    if (!entry) return new HttpResponse(null, { status: 404 });
    return HttpResponse.json(entry);
  }),

  http.post(`${base}/:id/avatar`, async ({ params, request }) => {
    const id = params['id'] as string;
    if (!mockStore.getChatbot(id)) return new HttpResponse(null, { status: 404 });
    const formData = await request.formData();
    const file = formData.get('file');
    if (!(file instanceof File)) {
      return new HttpResponse(JSON.stringify({ detail: 'Missing file' }), {
        status: 400,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    const avatarUrl = URL.createObjectURL(file);
    const updated = mockStore.updateChatbot(id, {
      branding: { ...mockStore.getChatbot(id)!.branding, avatar_url: avatarUrl },
    });
    return HttpResponse.json(updated);
  }),

  http.delete(`${base}/:id/avatar`, ({ params }) => {
    const id = params['id'] as string;
    if (!mockStore.getChatbot(id)) return new HttpResponse(null, { status: 404 });
    const updated = mockStore.updateChatbot(id, {
      branding: { ...mockStore.getChatbot(id)!.branding, avatar_url: null },
    });
    return HttpResponse.json(updated);
  }),

  http.post(`${base}/:id/header-logo`, async ({ params, request }) => {
    const id = params['id'] as string;
    if (!mockStore.getChatbot(id)) return new HttpResponse(null, { status: 404 });
    const formData = await request.formData();
    const file = formData.get('file');
    if (!(file instanceof File)) {
      return new HttpResponse(JSON.stringify({ detail: 'Missing file' }), {
        status: 400,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    const logoUrl = URL.createObjectURL(file);
    const updated = mockStore.updateChatbot(id, {
      branding: { ...mockStore.getChatbot(id)!.branding, header_logo_url: logoUrl },
    });
    return HttpResponse.json(updated);
  }),

  http.delete(`${base}/:id/header-logo`, ({ params }) => {
    const id = params['id'] as string;
    if (!mockStore.getChatbot(id)) return new HttpResponse(null, { status: 404 });
    const updated = mockStore.updateChatbot(id, {
      branding: { ...mockStore.getChatbot(id)!.branding, header_logo_url: null },
    });
    return HttpResponse.json(updated);
  }),
];
