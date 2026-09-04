import {
  LibraryCourse,
  LibraryFile,
  LibraryUrl,
  MoodleConnection,
} from '../../app/interfaces/library-i';
import { mockStore } from '../store/mock-store';
import { mockChatbotProcessing, mockChatbotReadyBasic } from './chatbots.fixture';

const baseDate = '2026-04-01T10:00:00.000Z';

// links point to the default mock chatbots so they open a real edit page
const linkedHistory = { id: mockChatbotReadyBasic.id, name: mockChatbotReadyBasic.name };
const linkedMaths = { id: mockChatbotProcessing.id, name: mockChatbotProcessing.name };

export const libraryFilesData: LibraryFile[] = [
  {
    id: 'lib-file-pdf',
    filename: 'chapitre-1-revolution-francaise.pdf',
    size: 3_145_728,
    mime_type: 'application/pdf',
    upload_date: baseDate,
    status: 'uploaded',
    is_free_text: false,
    knowledge_only: false,
    linked_chatbots: [
      linkedHistory,
      linkedMaths,
    ],
  },
  {
    id: 'lib-file-docx',
    filename: 'notes-de-cours.docx',
    size: 524_288,
    mime_type:
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    upload_date: baseDate,
    status: 'uploaded',
    is_free_text: false,
    knowledge_only: false,
    linked_chatbots: [linkedHistory],
  },
  {
    id: 'lib-file-slides',
    filename: 'presentation-cours.pptx',
    size: 6_291_456,
    mime_type:
      'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    upload_date: baseDate,
    status: 'uploaded',
    is_free_text: false,
    knowledge_only: false,
    linked_chatbots: [],
  },
  {
    id: 'lib-text-resume',
    filename: 'Résumé oral',
    size: 1024,
    mime_type: 'text/plain',
    upload_date: baseDate,
    status: 'uploaded',
    is_free_text: true,
    knowledge_only: false,
    linked_chatbots: [linkedMaths],
  },
];

// Extra files for the 'large-library' scenario, enough to span several pages.
export function largeLibraryFilesData(): LibraryFile[] {
  return Array.from({ length: 30 }, (_, i) => ({
    id: `lib-file-extra-${i + 1}`,
    filename: `document-${String(i + 1).padStart(2, '0')}.pdf`,
    size: 204_800 * (i + 1),
    mime_type: 'application/pdf',
    upload_date: baseDate,
    status: 'uploaded',
    is_free_text: false,
    knowledge_only: false,
    linked_chatbots: [],
  }));
}

export const libraryUrlsData: LibraryUrl[] = [
  {
    id: 'lib-url-revolution',
    url: 'https://fr.wikipedia.org/wiki/Revolution_francaise',
    display_name: 'fr.wikipedia.org/wiki/Revolution_francaise',
    added_at: baseDate,
    linked_chatbots: [linkedHistory],
    crawl_depth: 0,
    max_pages: 1,
    fetch_status: 'ready',
    failure_reason: null,
    failure_detail: null,
    title: 'Révolution française',
    last_fetched_at: baseDate,
    last_changed_at: baseDate,
    pages: [
      {
        id: 'lib-url-revolution-page',
        url: 'https://fr.wikipedia.org/wiki/Revolution_francaise',
        title: 'Révolution française',
        failure_reason: null,
        failure_detail: null,
        content_type: 'text/html',
        char_count: 18200,
        excerpt:
          'La Révolution française est une période de bouleversements politiques et sociaux en France...',
        last_fetched_at: baseDate,
        last_changed_at: baseDate,
      },
    ],
  },
  {
    id: 'lib-url-programme',
    url: 'https://men.public.lu/programmes/histoire/',
    display_name: 'men.public.lu/programmes/histoire',
    added_at: baseDate,
    linked_chatbots: [],
    crawl_depth: 1,
    max_pages: 25,
    fetch_status: 'ready',
    failure_reason: null,
    failure_detail: null,
    title: "Programmes d'histoire",
    last_fetched_at: baseDate,
    last_changed_at: baseDate,
    pages: [
      {
        id: 'lib-url-programme-index',
        url: 'https://men.public.lu/programmes/histoire/',
        title: "Programmes d'histoire",
        failure_reason: null,
        failure_detail: null,
        content_type: 'text/html',
        char_count: 4100,
        excerpt: "Les programmes d'histoire de l'enseignement secondaire...",
        last_fetched_at: baseDate,
        last_changed_at: baseDate,
      },
      {
        id: 'lib-url-programme-archive',
        url: 'https://men.public.lu/programmes/histoire/archives/',
        title: null,
        failure_reason: 'not_found',
        failure_detail: 'HTTP 404',
        content_type: null,
        char_count: 0,
        excerpt: null,
        last_fetched_at: baseDate,
        last_changed_at: baseDate,
      },
    ],
  },
  {
    id: 'lib-url-members',
    url: 'https://archive.example.com/members/1839',
    display_name: 'archive.example.com/members/1839',
    added_at: baseDate,
    linked_chatbots: [],
    crawl_depth: 0,
    max_pages: 1,
    fetch_status: 'failed',
    failure_reason: 'blocked',
    failure_detail: 'SCRAPE_ALL_ENGINES_FAILED: All scraping engines failed',
    title: null,
    last_fetched_at: baseDate,
    last_changed_at: null,
    pages: [],
  },
];

function course(
  id: string,
  name: string,
  activities: number,
  files: number
): LibraryCourse {
  return {
    course_id: id,
    course_name: name,
    selection_key: `course:${id}`,
    total_sections: 4,
    total_activities: activities,
    total_files: files,
    metadata_synced: true,
    last_metadata_sync: baseDate,
  };
}

// Courses per Moodle connection id.
export const libraryCoursesData: Record<string, LibraryCourse[]> = {
  'lib-moodle-uni': [
    course('101', 'Histoire contemporaine', 12, 8),
    course('102', 'Introduction à la sociologie', 9, 5),
    course('103', 'Méthodologie de recherche', 6, 3),
  ],
  'lib-moodle-formation': [
    course('201', 'Sécurité au travail', 5, 2),
    course('202', 'Onboarding RH', 7, 4),
  ],
};

// Library links of the mock chatbots; the PUT handlers mutate it so the UI
// reflects saves within a session. The no-files scenario starts with nothing linked.
export const chatbotSourcesState: {
  file_ids: string[];
  moodle: { datasource_id: string; course_ids: string[] }[];
  url_ids: string[];
} =
  mockStore.scenario === 'no-files'
    ? { file_ids: [], moodle: [], url_ids: [] }
    : {
        file_ids: ['lib-file-pdf', 'lib-text-resume'],
        moodle: [{ datasource_id: 'lib-moodle-uni', course_ids: ['101', '103'] }],
        url_ids: ['lib-url-revolution'],
      };

// Whether any source is linked; without one the API refuses to chat.
export function chatbotHasSources(): boolean {
  return (
    chatbotSourcesState.file_ids.length > 0 ||
    chatbotSourcesState.url_ids.length > 0 ||
    chatbotSourcesState.moodle.length > 0
  );
}

export const libraryConnectionsData: MoodleConnection[] = [
  {
    id: 'lib-moodle-uni',
    name: 'Moodle Université',
    domain: 'moodle.uni.lu',
    sync_status: 'ready',
    last_sync: baseDate,
    last_sync_error: null,
    course_count: 12,
    linked_chatbots: [linkedHistory],
  },
  {
    id: 'lib-moodle-formation',
    name: 'Portail formation',
    domain: 'learn.lmddc.lu',
    sync_status: 'error',
    last_sync: null,
    last_sync_error: 'Token expired',
    course_count: 4,
    linked_chatbots: [],
  },
];
