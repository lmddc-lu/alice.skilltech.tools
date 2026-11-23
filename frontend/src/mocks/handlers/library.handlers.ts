import { http, HttpResponse } from 'msw';
import { environment } from '../../environments/environment';
import {
  libraryConnectionsData,
  libraryCoursesData,
  libraryFilesData,
  libraryUrlsData,
  largeLibraryFilesData,
} from '../fixtures/library.fixture';
import { mockStore } from '../store/mock-store';
import {
  LibraryFile,
  LibraryUrl,
  LinkedChatbotInfo,
  MoodleConnection,
  RejectedLibraryUrl,
} from '../../app/interfaces/library-i';

const base = `${environment.apiBaseUrl}/library`;

// how long the mock metadata sync of a Moodle connection runs
const MOODLE_SYNC_DELAY_MS = 6000;

// Keeps only the links to chatbots the current scenario has, so a link never
// opens a missing chatbot.
function withExistingChatbots<T extends { linked_chatbots: LinkedChatbotInfo[] }>(item: T): T {
  return {
    ...item,
    linked_chatbots: item.linked_chatbots.filter(
      (chatbot) => mockStore.getChatbot(chatbot.id) !== undefined
    ),
  };
}

// a file as the API lists it right after upload
function newLibraryFile(
  filename: string,
  size: number,
  mimeType: string,
  isFreeText: boolean
): LibraryFile {
  return {
    id: `lib-file-${crypto.randomUUID()}`,
    filename,
    size,
    mime_type: mimeType,
    upload_date: new Date().toISOString(),
    status: 'uploaded',
    is_free_text: isFreeText,
    knowledge_only: false,
    linked_chatbots: [],
  };
}

// The API refuses to delete a library item while a chatbot links it.
function deletionBlocked(
  linked: LinkedChatbotInfo[],
  message: string,
  suggestion: string
): Response {
  return HttpResponse.json(
    {
      detail: {
        message,
        linked_chatbots: linked.map((chatbot) => chatbot.name),
        chatbot_count: linked.length,
        suggestion,
      },
    },
    { status: 409 }
  );
}

// Stand-in for the metadata sync worker: the connection is processing for a
// few seconds, then ready.
function startMoodleSync(connection: MoodleConnection): void {
  connection.sync_status = 'processing';
  setTimeout(() => {
    connection.sync_status = 'ready';
    connection.last_sync = new Date().toISOString();
    connection.last_sync_error = null;
  }, MOODLE_SYNC_DELAY_MS);
}

export const libraryHandlers = [
  http.get(`${base}/files`, () => {
    const files =
      mockStore.scenario === 'large-library'
        ? [...libraryFilesData, ...largeLibraryFilesData()]
        : libraryFilesData;
    return HttpResponse.json({
      files: files.map(withExistingChatbots),
      total_files: files.length,
      storage_limit_bytes: 1024 ** 3,
    });
  }),

  // every upload succeeds; the browser already filters unsupported types
  http.post(`${base}/files`, async ({ request }) => {
    const formData = await request.formData();
    const uploaded = formData
      .getAll('files')
      .filter((x): x is File => x instanceof File)
      .map((file) =>
        newLibraryFile(file.name, file.size, file.type || 'application/octet-stream', false)
      );
    libraryFilesData.unshift(...uploaded);
    return HttpResponse.json({ uploaded, failed: [] });
  }),

  http.post(`${base}/text-entries`, async ({ request }) => {
    const body = (await request.json()) as { title: string; content: string };
    const entry = newLibraryFile(`${body.title}.txt`, body.content.length, 'text/plain', true);
    libraryFilesData.unshift(entry);
    return HttpResponse.json(entry);
  }),

  http.delete(`${base}/files/:id`, ({ params }) => {
    const index = libraryFilesData.findIndex((f) => f.id === params['id']);
    if (index < 0) return new HttpResponse(null, { status: 404 });
    const linked = withExistingChatbots(libraryFilesData[index]!).linked_chatbots;
    if (linked.length > 0) {
      return deletionBlocked(
        linked,
        'Cannot delete file. It is used by chatbots.',
        'Unlink the file from those chatbots first.'
      );
    }
    libraryFilesData.splice(index, 1);
    return HttpResponse.json({ message: 'File deleted successfully', file_id: params['id'] });
  }),

  // text entries keep no body in the fixtures, so the mock serves a stand-in
  http.get(`${base}/files/:id/text`, ({ params }) => {
    const file = libraryFilesData.find((f) => f.id === params['id']);
    if (!file || !file.is_free_text) return new HttpResponse(null, { status: 404 });
    return HttpResponse.json({
      id: file.id,
      title: file.filename.replace(/\.txt$/, ''),
      content: `Contenu de ${file.filename}`,
    });
  }),

  http.put(`${base}/text-entries/:id`, async ({ params, request }) => {
    const file = libraryFilesData.find((f) => f.id === params['id']);
    if (!file || !file.is_free_text) return new HttpResponse(null, { status: 404 });
    const body = (await request.json()) as { title: string; content: string };
    file.filename = `${body.title}.txt`;
    file.size = body.content.length;
    return HttpResponse.json({
      id: file.id,
      title: body.title,
      content: body.content,
      chatbots_reindexed: withExistingChatbots(file).linked_chatbots.length,
      reindex_errors: [],
    });
  }),

  http.put(`${base}/files/:id/knowledge-only`, async ({ params, request }) => {
    const file = libraryFilesData.find((f) => f.id === params['id']);
    if (!file) return new HttpResponse(null, { status: 404 });
    const body = (await request.json()) as { knowledge_only: boolean };
    file.knowledge_only = body.knowledge_only;
    return HttpResponse.json(withExistingChatbots(file));
  }),

  http.put(`${base}/files/:id/name`, async ({ params, request }) => {
    const file = libraryFilesData.find((f) => f.id === params['id']);
    if (!file) return new HttpResponse(null, { status: 404 });
    const body = (await request.json()) as { name: string };
    const dot = file.filename.lastIndexOf('.');
    const extension = dot > 0 ? file.filename.slice(dot) : '';
    file.filename = body.name.endsWith(extension) ? body.name : `${body.name}${extension}`;
    return HttpResponse.json(withExistingChatbots(file));
  }),

  http.get(`${base}/urls`, () => {
    return HttpResponse.json({
      urls: libraryUrlsData.map(withExistingChatbots),
      total_urls: libraryUrlsData.length,
      pages_used: libraryUrlsData.reduce(
        (sum, entry) => sum + (entry.crawl_depth === 0 ? 1 : entry.max_pages),
        0
      ),
      limits: {
        max_crawl_depth: 2,
        max_crawl_pages: 25,
        chatbot_pages: 50,
        library_pages: 200,
        urls_per_add: 50,
      },
      enabled: true,
    });
  }),

  // added pages come back as fetched right away; a real fetch runs in the
  // worker and the list reports it as "fetching" until it lands
  http.post(`${base}/urls`, async ({ request }) => {
    const body = (await request.json()) as {
      urls: string[];
      crawl_depth: number;
      max_pages: number;
    };
    const known = new Set(libraryUrlsData.map((entry) => entry.url));
    const added: LibraryUrl[] = [];
    const rejected: RejectedLibraryUrl[] = [];
    for (const url of body.urls) {
      if (!url.startsWith('https://')) {
        rejected.push({
          url,
          reason: 'not_https',
          detail: `Only https URLs are allowed, got '${url}'`,
        });
        continue;
      }
      if (known.has(url)) {
        rejected.push({
          url,
          reason: 'duplicate',
          detail: 'This web page is already in your library',
        });
        continue;
      }
      const now = new Date().toISOString();
      const entry: LibraryUrl = {
        id: `lib-url-${crypto.randomUUID()}`,
        url,
        display_name: url.replace(/^https:\/\//, '').replace(/\/$/, ''),
        added_at: now,
        linked_chatbots: [],
        crawl_depth: body.crawl_depth,
        max_pages: body.max_pages,
        fetch_status: 'ready',
        failure_reason: null,
        failure_detail: null,
        title: 'Mock page',
        last_fetched_at: now,
        last_changed_at: now,
        pages: [
          {
            id: `page-${crypto.randomUUID()}`,
            url,
            title: 'Mock page',
            failure_reason: null,
            failure_detail: null,
            content_type: 'text/html',
            char_count: 2400,
            excerpt: 'Mock excerpt of the fetched page.',
            last_fetched_at: now,
            last_changed_at: now,
          },
        ],
      };
      libraryUrlsData.unshift(entry);
      known.add(url);
      added.push(entry);
    }
    return HttpResponse.json({ added, rejected });
  }),

  http.get(`${base}/urls/:id/pages/:pageId/content`, ({ params }) => {
    const page = libraryUrlsData
      .find((entry) => entry.id === params['id'])
      ?.pages.find((p) => p.id === params['pageId']);
    if (!page || page.failure_reason !== null) {
      return HttpResponse.json({ detail: 'Page not found' }, { status: 404 });
    }
    return HttpResponse.json({
      id: page.id,
      url: page.url,
      content: `# ${page.title ?? page.url}\n\n${page.excerpt ?? ''}`,
    });
  }),

  http.post(`${base}/urls/:id/refetch`, ({ params }) => {
    const entry = libraryUrlsData.find((u) => u.id === params['id']);
    if (!entry) return new HttpResponse(null, { status: 404 });
    entry.last_fetched_at = new Date().toISOString();
    return HttpResponse.json({
      chatbots_syncing: withExistingChatbots(entry).linked_chatbots,
      sync_errors: [],
    });
  }),

  http.patch(`${base}/urls/:id`, async ({ params, request }) => {
    const entry = libraryUrlsData.find((u) => u.id === params['id']);
    if (!entry) return new HttpResponse(null, { status: 404 });
    const body = (await request.json()) as {
      crawl_depth: number;
      max_pages: number;
    };
    // same chatbot page budget check as the API (50 pages, a crawl counts
    // its page cap)
    const budget = (e: { crawl_depth: number; max_pages: number }) =>
      e.crawl_depth === 0 ? 1 : e.max_pages;
    const overBudget = withExistingChatbots(entry).linked_chatbots.filter(
      (chatbot) =>
        libraryUrlsData
          .filter((other) => other.id !== entry.id)
          .filter((other) =>
            withExistingChatbots(other).linked_chatbots.some((c) => c.id === chatbot.id)
          )
          .reduce((sum, other) => sum + budget(other), budget(body)) > 50
    );
    if (overBudget.length > 0) {
      return HttpResponse.json(
        {
          detail: {
            code: 'url_chatbot_budget_exceeded',
            message: 'A chatbot may use at most 50 web pages',
            max: 50,
            chatbots: overBudget.map((chatbot) => chatbot.name),
          },
        },
        { status: 400 }
      );
    }
    entry.crawl_depth = body.crawl_depth;
    entry.max_pages = body.max_pages;
    entry.last_fetched_at = new Date().toISOString();
    return HttpResponse.json({
      chatbots_syncing: withExistingChatbots(entry).linked_chatbots,
      sync_errors: [],
    });
  }),

  http.delete(`${base}/urls/:id`, ({ params }) => {
    const index = libraryUrlsData.findIndex((u) => u.id === params['id']);
    if (index < 0) return new HttpResponse(null, { status: 404 });
    const linked = withExistingChatbots(libraryUrlsData[index]!).linked_chatbots;
    if (linked.length > 0) {
      return deletionBlocked(
        linked,
        'Cannot delete web page. It is used by chatbots.',
        'Unlink the web page from those chatbots first.'
      );
    }
    libraryUrlsData.splice(index, 1);
    return HttpResponse.json({ message: 'Web page deleted successfully', url_id: params['id'] });
  }),

  http.get(`${base}/moodle`, () => {
    return HttpResponse.json({
      connections: libraryConnectionsData.map(withExistingChatbots),
      total_connections: libraryConnectionsData.length,
    });
  }),

  // the mock accepts any URL and token; the API verifies them against Moodle
  http.post(`${base}/moodle`, async ({ request }) => {
    const body = (await request.json()) as {
      name: string;
      moodle_url: string;
      token: string;
    };
    const connection: MoodleConnection = {
      id: `lib-moodle-${crypto.randomUUID()}`,
      name: body.name,
      domain: body.moodle_url.replace(/\/+$/, ''),
      sync_status: 'pending',
      last_sync: null,
      last_sync_error: null,
      course_count: 0,
      linked_chatbots: [],
    };
    libraryConnectionsData.push(connection);
    startMoodleSync(connection);
    return HttpResponse.json({ connection, sync_started: true, sync_error: null });
  }),

  http.patch(`${base}/moodle/:id`, async ({ params, request }) => {
    const connection = libraryConnectionsData.find((c) => c.id === params['id']);
    if (!connection) return new HttpResponse(null, { status: 404 });
    const body = (await request.json()) as { name?: string; token?: string };
    if (body.name !== undefined) connection.name = body.name;
    return HttpResponse.json(withExistingChatbots(connection));
  }),

  http.post(`${base}/moodle/:id/sync`, ({ params }) => {
    const connection = libraryConnectionsData.find((c) => c.id === params['id']);
    if (!connection) return new HttpResponse(null, { status: 404 });
    startMoodleSync(connection);
    return HttpResponse.json({
      chatbots_syncing: withExistingChatbots(connection).linked_chatbots,
      sync_errors: [],
    });
  }),

  http.get(`${base}/moodle/:id/courses`, ({ params }) => {
    const connectionId = params['id'] as string;
    const courses = libraryCoursesData[connectionId] ?? [];
    return HttpResponse.json({
      datasource_id: connectionId,
      courses,
      total_courses: courses.length,
    });
  }),

  http.post(`${base}/moodle/:id/courses/refresh`, ({ params }) => {
    const connectionId = params['id'] as string;
    const courses = libraryCoursesData[connectionId] ?? [];
    return HttpResponse.json({
      datasource_id: connectionId,
      courses,
      total_courses: courses.length,
    });
  }),

  http.delete(`${base}/moodle/:id`, ({ params }) => {
    const index = libraryConnectionsData.findIndex((c) => c.id === params['id']);
    if (index < 0) return new HttpResponse(null, { status: 404 });
    const linked = withExistingChatbots(libraryConnectionsData[index]!).linked_chatbots;
    if (linked.length > 0) {
      return deletionBlocked(
        linked,
        'Cannot delete Moodle connection. It is used by chatbots.',
        'Unlink the connection from those chatbots first.'
      );
    }
    libraryConnectionsData.splice(index, 1);
    return HttpResponse.json({
      message: 'Moodle connection deleted successfully',
      datasource_id: params['id'],
    });
  }),
];
