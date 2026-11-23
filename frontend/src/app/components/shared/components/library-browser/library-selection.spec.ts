import {
  LibraryUrl,
  LinkedChatbotInfo,
  URL_CHATBOT_BUDGET_EXCEEDED,
  URL_LIBRARY_BUDGET_EXCEEDED,
  UrlLimits,
} from '../../../../interfaces/library-i';
import { crawlBudgetRefusal } from './library-selection';

const LIMITS: UrlLimits = {
  max_crawl_depth: 2,
  max_crawl_pages: 25,
  chatbot_pages: 50,
  library_pages: 200,
  urls_per_add: 50,
};

const HISTOIRE: LinkedChatbotInfo = { id: 'bot-1', name: 'Histoire' };
const GEO: LinkedChatbotInfo = { id: 'bot-2', name: 'Géo' };

function entry(
  id: string,
  crawlDepth: number,
  maxPages: number,
  linked: LinkedChatbotInfo[]
): LibraryUrl {
  return {
    id,
    url: `https://${id}.example.com/`,
    display_name: `${id}.example.com`,
    added_at: '2026-11-23T10:00:00Z',
    linked_chatbots: linked,
    crawl_depth: crawlDepth,
    max_pages: maxPages,
    fetch_status: 'ready',
    failure_reason: null,
    failure_detail: null,
    title: null,
    last_fetched_at: null,
    last_changed_at: null,
    pages: [],
  };
}

describe('crawlBudgetRefusal', () => {
  // Histoire: 1 + 24 + 24 = 49 of its 50 pages; Géo: only the edited page
  const edited = entry('a', 0, 1, [HISTOIRE, GEO]);
  const urls = [edited, entry('b', 1, 24, [HISTOIRE]), entry('c', 1, 24, [HISTOIRE])];

  it('accepts settings that keep every linked chatbot within its budget', () => {
    expect(crawlBudgetRefusal(edited, 0, 1, urls, LIMITS)).toBeNull();
  });

  it('names only the chatbots whose budget the new settings exceed', () => {
    const refusal = crawlBudgetRefusal(edited, 1, 3, urls, LIMITS);

    expect(refusal?.code).toBe(URL_CHATBOT_BUDGET_EXCEEDED);
    expect(refusal?.max).toBe(50);
    expect(refusal?.chatbots).toEqual(['Histoire']);
  });

  it('checks the library budget before the chatbot budgets', () => {
    const refusal = crawlBudgetRefusal(edited, 1, 3, urls, { ...LIMITS, library_pages: 50 });

    expect(refusal?.code).toBe(URL_LIBRARY_BUDGET_EXCEEDED);
    expect(refusal?.max).toBe(50);
  });
});
