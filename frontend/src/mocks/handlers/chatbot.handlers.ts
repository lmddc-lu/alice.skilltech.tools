import { http, HttpResponse } from 'msw';
import { environment } from '../../environments/environment';
import { mockStore } from '../store/mock-store';
import {
  mockDeletedExport,
  mockExportBlockedChatbotId,
  mockExportBlockedCourses,
  mockExportOverCapChatbotId,
  mockImportProblems,
  mockImportReport,
  toChatbotI,
} from '../fixtures/chatbots.fixture';
import {
  chatbotHasSources,
  chatbotSourcesState,
  libraryFilesData,
  libraryUrlsData,
} from '../fixtures/library.fixture';
import { LibraryFile } from '../../app/interfaces/library-i';
import { LocalizedSuggestions, LocalizedText } from '../../app/core/interface-language';
import { CHATBOT_PASSWORD_REQUIRED } from '../../app/core/chat-password';
import {
  ChatbotFile,
  ChatbotItem,
  ChatbotPersonaType,
  ChatbotStatus,
  ChatbotUpdate,
  JobFileState,
  ReindexSchedule,
} from '../../app/interfaces/chatbot-i';
import {
  ChatbotExportStatus,
  IMPORT_MAX_ARCHIVE_BYTES,
} from '../../app/services/chatbot/chatbot.service';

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
  promptSuggestions: LocalizedSuggestions,
  openingQuestion: LocalizedText,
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
    index_upgrade_available: false,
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

// Mock export jobs by chatbot. A running export adds 4 entries per poll of
// the latest export and completes once all are added.
interface MockExport {
  status: ChatbotExportStatus;
  polls: number;
}

const MOCK_EXPORT_ENTRIES = 12;
const MOCK_EXPORT_BYTES = 4 * 1024 * 1024;
const MOCK_EXPORT_OVER_CAP_BYTES = 150 * 1024 * 1024;

const mockExports = new Map<string, MockExport>([
  [mockExportBlockedChatbotId, { status: mockDeletedExport(), polls: 0 }],
]);

function advanceExport(chatbotId: string, entry: MockExport): ChatbotExportStatus {
  const status = entry.status.status;
  if (status !== 'pending' && status !== 'running') return entry.status;
  entry.polls += 1;
  const added = entry.polls * 4;
  if (added < MOCK_EXPORT_ENTRIES) {
    entry.status = {
      ...entry.status,
      status: 'running',
      progress_message: `Added ${added} of ${MOCK_EXPORT_ENTRIES} entries`,
    };
  } else {
    const size =
      chatbotId === mockExportOverCapChatbotId
        ? MOCK_EXPORT_OVER_CAP_BYTES
        : MOCK_EXPORT_BYTES;
    const completedAt = Date.now();
    entry.status = {
      ...entry.status,
      status: 'completed',
      progress_message: 'Uploading archive',
      completed_at: new Date(completedAt).toISOString(),
      size_bytes: size,
      over_import_cap: size > IMPORT_MAX_ARCHIVE_BYTES,
      archive_available: true,
      // the API default EXPORT_RETENTION_HOURS
      expires_at: new Date(completedAt + 24 * 60 * 60 * 1000).toISOString(),
    };
  }
  return entry.status;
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

  // the API refuses an order that does not list every chatbot exactly once
  http.put(`${base}/order`, async ({ request }) => {
    const body = (await request.json()) as { chatbot_ids: string[] };
    const known = new Set(mockStore.listChatbots().map((item) => item.id));
    const ids = body.chatbot_ids;
    if (new Set(ids).size !== ids.length) {
      return HttpResponse.json(
        { detail: 'chatbot_ids lists the same chatbot more than once' },
        { status: 400 }
      );
    }
    if (ids.length !== known.size || ids.some((id) => !known.has(id))) {
      return HttpResponse.json(
        { detail: `chatbot_ids must list each of your ${known.size} chatbots once` },
        { status: 409 }
      );
    }
    mockStore.reorderChatbots(ids);
    return new HttpResponse(null, { status: 204 });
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
      body.prompt_suggestions ?? {},
      body.opening_question ?? {},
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
    const id = params['id'] as string;
    // the API takes the branding colours flat and returns them under branding
    const { accent_color, header_color, ...patch } = (await request.json()) as ChatbotUpdate;
    // read after the body, so a concurrent patch's branding is not overwritten
    const chatbot = mockStore.getChatbot(id);
    if (!chatbot) return new HttpResponse(null, { status: 404 });
    const updated = mockStore.updateChatbot(id, {
      ...(patch as Partial<ChatbotItem>),
      branding: {
        ...chatbot.branding,
        ...(accent_color !== undefined && { accent_color }),
        ...(header_color !== undefined && { header_color }),
      },
    });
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

  http.get(`${base}/:id/sources`, ({ params }) => {
    return HttpResponse.json({
      chatbot_id: params['id'],
      file_ids: chatbotSourcesState.file_ids,
      moodle: chatbotSourcesState.moodle,
      url_ids: chatbotSourcesState.url_ids,
    });
  }),

  http.get(
    `${base}/:id/sources/urls/:urlId/pages/:pageId/parsed-content`,
    ({ params }) => {
      const page = libraryUrlsData
        .find((u) => u.id === params['urlId'])
        ?.pages.find((p) => p.id === params['pageId']);
      if (!page) return new HttpResponse(null, { status: 404 });
      const name = page.title ?? page.url;
      return HttpResponse.json({
        file_name: name,
        total_chunks: 2,
        content: `# ${name}\n\nTexte extrait de la page lors de la dernière synchronisation.\n\n- Section 1\n- Section 2\n`,
      });
    }
  ),

  http.get(`${base}/:id/sources/urls`, ({ params }) => {
    return HttpResponse.json({
      chatbot_id: params['id'],
      urls: libraryUrlsData
        .filter((entry) => chatbotSourcesState.url_ids.includes(entry.id))
        .map((entry) => ({
          id: entry.id,
          url: entry.url,
          display_name: entry.display_name,
          title: entry.title,
          crawl_depth: entry.crawl_depth,
          fetch_status: entry.fetch_status,
          failure_reason: entry.failure_reason,
          last_fetched_at: entry.last_fetched_at,
          pages: entry.pages.map((page) => ({
            id: page.id,
            url: page.url,
            title: page.title,
            failure_reason: page.failure_reason,
            ingestion_state: page.failure_reason ? null : 'ingested',
            ingestion_error: null,
            ingestion_error_code: null,
          })),
        })),
    });
  }),

  http.put(`${base}/:id/sources`, async ({ params, request }) => {
    const body = (await request.json()) as {
      file_ids: string[];
      url_ids: string[];
      moodle: { datasource_id: string; course_ids: string[] }[];
    };
    const id = params['id'] as string;
    // mirror library file links into the chatbot file list served by GET /files
    const previousFileIds = chatbotSourcesState.file_ids;
    previousFileIds
      .filter((fileId) => !body.file_ids.includes(fileId))
      .forEach((fileId) => mockStore.removeFile(id, fileId));
    libraryFilesData
      .filter((file) => body.file_ids.includes(file.id) && !previousFileIds.includes(file.id))
      .forEach((file) => mockStore.addFile(id, fileFromLibrary(file)));
    chatbotSourcesState.file_ids = body.file_ids;
    chatbotSourcesState.url_ids = body.url_ids;
    chatbotSourcesState.moodle = body.moodle.filter(
      (link) => link.course_ids.length > 0
    );
    const hasContent =
      chatbotSourcesState.file_ids.length > 0 ||
      chatbotSourcesState.url_ids.length > 0 ||
      chatbotSourcesState.moodle.length > 0;
    if (hasContent) mockStore.beginReindex(id);
    return HttpResponse.json({
      chatbot_id: id,
      file_ids: chatbotSourcesState.file_ids,
      url_ids: chatbotSourcesState.url_ids,
      moodle: chatbotSourcesState.moodle,
      changed: true,
      reindexing: hasContent,
      reindex_error: null,
      index_cleared: !hasContent,
    });
  }),

  http.post(`${base}/:id/export`, ({ params }) => {
    const id = params['id'] as string;
    if (!mockStore.getChatbot(id)) return new HttpResponse(null, { status: 404 });
    if (id === mockExportBlockedChatbotId) {
      return HttpResponse.json(
        {
          detail: {
            code: 'courses_never_synced',
            courses: mockExportBlockedCourses,
          },
        },
        { status: 409 }
      );
    }
    const current = mockExports.get(id)?.status;
    if (current && (current.status === 'pending' || current.status === 'running')) {
      return HttpResponse.json(
        { detail: { code: 'export_already_running', job_id: current.job_id } },
        { status: 409 }
      );
    }
    const jobId = uid('job-export');
    mockExports.set(id, {
      polls: 0,
      status: {
        job_id: jobId,
        status: 'pending',
        progress_message: null,
        created_at: new Date().toISOString(),
        completed_at: null,
        size_bytes: null,
        over_import_cap: null,
        archive_available: false,
        expires_at: null,
        error_code: null,
        error_message: null,
      },
    });
    return HttpResponse.json({ job_id: jobId }, { status: 202 });
  }),

  http.get(`${base}/:id/exports/latest`, ({ params }) => {
    const id = params['id'] as string;
    const entry = mockExports.get(id);
    if (!entry) {
      return HttpResponse.json({ detail: 'Chatbot has no export' }, { status: 404 });
    }
    return HttpResponse.json(advanceExport(id, entry));
  }),

  http.get(`${base}/:id/exports/:jobId/download`, ({ params }) => {
    const entry = mockExports.get(params['id'] as string);
    const jobId = params['jobId'] as string;
    if (!entry || entry.status.job_id !== jobId) {
      return HttpResponse.json({ detail: 'Export not found' }, { status: 404 });
    }
    if (entry.status.status !== 'completed') {
      return HttpResponse.json(
        { detail: { code: 'export_not_ready', job_id: jobId } },
        { status: 409 }
      );
    }
    if (!entry.status.archive_available) {
      return HttpResponse.json(
        { detail: { code: 'archive_deleted', job_id: jobId } },
        { status: 410 }
      );
    }
    // the empty zip: an end of central directory record only
    const emptyZip = new Uint8Array([0x50, 0x4b, 0x05, 0x06, ...new Array(18).fill(0)]);
    return new HttpResponse(emptyZip, {
      headers: {
        'Content-Type': 'application/zip',
        'Content-Disposition': 'attachment; filename="chatbot-export.zip"',
      },
    });
  }),

  http.post(`${base}/import`, async ({ request }) => {
    const form = await request.formData();
    const archive = form.get('archive');
    if (!(archive instanceof File)) {
      return HttpResponse.json({ detail: 'archive is required' }, { status: 422 });
    }
    const name = archive.name.toLowerCase();
    if (name.includes('too-large')) {
      // the proxy in front of the API answers with an HTML page
      return new HttpResponse('<html><body>413 Request Entity Too Large</body></html>', {
        status: 413,
        headers: { 'Content-Type': 'text/html' },
      });
    }
    if (name.includes('invalid')) {
      return HttpResponse.json(
        { detail: { problems: mockImportProblems } },
        { status: 422 }
      );
    }
    const chatbot = newChatbot(
      archive.name.replace(/\.zip$/i, ''),
      null,
      'teacher',
      null,
      true,
      false,
      {},
      {},
      ['FILE']
    );
    mockStore.addChatbot({
      chatbot,
      files: [],
      jobFiles: [],
      jobProgress: { current: 0, total: 0 },
    });
    mockStore.beginReindex(chatbot.id);
    return HttpResponse.json(
      { chatbot_id: chatbot.id, report: mockImportReport },
      { status: 201 }
    );
  }),
];
