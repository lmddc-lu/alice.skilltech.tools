import {
  LibraryUrl,
  URL_CHATBOT_BUDGET_EXCEEDED,
  URL_LIBRARY_BUDGET_EXCEEDED,
  UrlBudgetRefusal,
  UrlLimits,
} from '../../../../interfaces/library-i';

// Sources picked for a chatbot. Course keys are "{connectionId}:{courseId}".
export interface SourceSelection {
  fileIds: Set<string>;
  urlIds: Set<string>;
  courseKeys: Set<string>;
}

// Turns the library into the source picker of one chatbot: rows get a
// checkbox, the chatbot's sources are listed first, and Moodle connections
// open onto their courses.
export interface SourcePicker {
  chatbotId: string;
  // sources linked to the chatbot when the picker opened
  linked: SourceSelection;
}

// pages a library web page may produce, as the API counts them
export function urlPageBudget(entry: LibraryUrl): number {
  return entry.crawl_depth === 0 ? 1 : entry.max_pages;
}

// The refusal the API would give new crawl settings of an entry, so it shows
// before the user is asked to confirm the update: the library page budget
// first, then the budget of each chatbot linking the entry. Mirrors the
// checks of PATCH /library/urls/{id}, which stays the authority.
export function crawlBudgetRefusal(
  entry: LibraryUrl,
  crawlDepth: number,
  maxPages: number,
  urls: LibraryUrl[],
  limits: UrlLimits
): UrlBudgetRefusal | null {
  const newBudget = urlPageBudget({ ...entry, crawl_depth: crawlDepth, max_pages: maxPages });
  const others = urls.filter((other) => other.id !== entry.id);
  const pagesOf = (entries: LibraryUrl[]) =>
    entries.reduce((sum, other) => sum + urlPageBudget(other), 0);

  if (pagesOf(others) + newBudget > limits.library_pages) {
    return {
      code: URL_LIBRARY_BUDGET_EXCEEDED,
      message: `Your library is limited to ${limits.library_pages} web pages`,
      max: limits.library_pages,
    };
  }
  const overBudget = entry.linked_chatbots.filter(
    (chatbot) =>
      pagesOf(
        others.filter((other) => other.linked_chatbots.some((c) => c.id === chatbot.id))
      ) +
        newBudget >
      limits.chatbot_pages
  );
  if (overBudget.length > 0) {
    return {
      code: URL_CHATBOT_BUDGET_EXCEEDED,
      message: `A chatbot may use at most ${limits.chatbot_pages} web pages`,
      max: limits.chatbot_pages,
      chatbots: overBudget.map((chatbot) => chatbot.name),
    };
  }
  return null;
}

export function courseKey(connectionId: string, courseId: string): string {
  return `${connectionId}:${courseId}`;
}

// Connection id of a "{connectionId}:{courseId}" course key.
export function courseKeyConnection(key: string): string {
  return key.slice(0, key.indexOf(':'));
}

// Course id of a "{connectionId}:{courseId}" course key.
export function courseKeyCourse(key: string): string {
  return key.slice(key.indexOf(':') + 1);
}

// What saving would do to one item: link it, unlink it, or leave it as is.
export type SelectionChange = 'added' | 'removed' | 'unchanged';

export function selectionChange(
  initial: Set<string>,
  current: Set<string>,
  id: string
): SelectionChange {
  if (current.has(id) && !initial.has(id)) return 'added';
  if (initial.has(id) && !current.has(id)) return 'removed';
  return 'unchanged';
}

// Copy of `ids` with `id` added when missing, removed when present.
export function toggledId(ids: Set<string>, id: string): Set<string> {
  const next = new Set(ids);
  if (next.has(id)) {
    next.delete(id);
  } else {
    next.add(id);
  }
  return next;
}

// Copy of `ids` without `id`.
export function withoutId(ids: Set<string>, id: string): Set<string> {
  const next = new Set(ids);
  next.delete(id);
  return next;
}

// Number of ids in `current` that are missing from `reference`.
function countMissing(reference: Set<string>, current: Set<string>): number {
  let missing = 0;
  for (const id of current) {
    if (!reference.has(id)) missing++;
  }
  return missing;
}

export function sameIds(a: Set<string>, b: Set<string>): boolean {
  return a.size === b.size && countMissing(a, b) === 0;
}

// Items that saving `selected` would link, across the three families.
export function countAdded(
  linked: SourceSelection,
  selected: SourceSelection
): number {
  return (
    countMissing(linked.fileIds, selected.fileIds) +
    countMissing(linked.urlIds, selected.urlIds) +
    countMissing(linked.courseKeys, selected.courseKeys)
  );
}

// Items that saving `selected` would unlink, across the three families.
export function countRemoved(
  linked: SourceSelection,
  selected: SourceSelection
): number {
  return countAdded(selected, linked);
}

export function selectionSize(selection: SourceSelection): number {
  return (
    selection.fileIds.size + selection.urlIds.size + selection.courseKeys.size
  );
}

export function copySelection(selection: SourceSelection): SourceSelection {
  return {
    fileIds: new Set(selection.fileIds),
    urlIds: new Set(selection.urlIds),
    courseKeys: new Set(selection.courseKeys),
  };
}
