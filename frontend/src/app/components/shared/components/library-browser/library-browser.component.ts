import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  OnInit,
  afterNextRender,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
  viewChild,
  WritableSignal,
} from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';
import { NgTemplateOutlet } from '@angular/common';
import { Menu, MenuContent, MenuItem, MenuTrigger } from '@angular/aria/menu';
import { Tab, TabContent, TabList, TabPanel, Tabs } from '@angular/aria/tabs';
import { Combobox, ComboboxPopup, ComboboxWidget } from '@angular/aria/combobox';
import { Listbox, Option } from '@angular/aria/listbox';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Observable, Subscription } from 'rxjs';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { LibraryService } from '../../../../services/library/library.service';
import {
  LibraryCourse,
  LibraryFile,
  LibraryUploadErrorCode,
  LibraryUploadFailure,
  LibraryUrl,
  LinkedChatbotInfo,
  LinkedChatbotsSync,
  LinkedDeletionErrorDetail,
  MoodleConnection,
  URL_CHATBOT_BUDGET_EXCEEDED,
  URL_LIBRARY_BUDGET_EXCEEDED,
  UrlBudgetRefusal,
  UrlLimits,
} from '../../../../interfaces/library-i';
import { MlangPipe } from '../../../../core/mlang.pipe';
import { PluralKeyPipe } from '../../../../core/plural-key.pipe';
import { mediaQuerySignal } from '../../../../core/media-query';
import {
  TextEntryDialogComponent,
  TextEntrySaveEvent,
} from '../text-entry-dialog/text-entry-dialog.component';
import { UrlAdderComponent } from '../url-adder/url-adder.component';
import {
  UrlCrawlDialogComponent,
  UrlCrawlSaveEvent,
} from '../url-crawl-dialog/url-crawl-dialog.component';
import { UrlFetchStatusComponent } from '../url-fetch-status/url-fetch-status.component';
import { LastRefreshedComponent } from '../last-refreshed/last-refreshed.component';
import { LinkedChatbotsComponent } from '../linked-chatbots/linked-chatbots.component';
import {
  PendingReindex,
  ReindexConfirmDialogComponent,
} from '../reindex-confirm-dialog/reindex-confirm-dialog.component';
import { ConfirmDialogComponent } from '../confirm-dialog/confirm-dialog.component';
import {
  FilePreview,
  FilePreviewModalComponent,
} from '../file-preview-modal/file-preview-modal.component';
import { PaginationComponent } from '../pagination/pagination.component';
import { LibraryUrlBrowserComponent } from '../library-url-browser/library-url-browser.component';
import { MoodleConnectionDialogComponent } from '../moodle-connection-dialog/moodle-connection-dialog.component';
import { ModalDialogDirective } from '../../../../core/modal-dialog.directive';
import { _IdGenerator } from '@angular/cdk/a11y';
import {
  ACCEPTED_FILE_INPUT,
  checkUploads,
  UPLOAD_ERROR_KEYS,
} from './library-uploads';
import {
  SelectionChange,
  SourcePicker,
  SourceSelection,
  copySelection,
  courseKey,
  courseKeyConnection,
  sameIds,
  selectionChange,
  toggledId,
  crawlBudgetRefusal,
  urlPageBudget,
  withoutId,
} from './library-selection';
import { fileKind } from './file-kind';

// Source-type views of the library rail.
export type LibraryView = 'all' | 'files' | 'text' | 'moodle' | 'urls';

// "Used by" filter choice standing for items no other chatbot uses.
export const UNUSED_FILTER_ID = 'unused';

export interface UsedByOption {
  id: string;
  name: string;
  count: number;
}

// One item of the list. Pages run over files, then connections, then web
// pages; the picker lists the chatbot's own sources first.
export type LibraryRow =
  | { kind: 'file'; file: LibraryFile }
  | { kind: 'connection'; connection: MoodleConnection }
  | { kind: 'url'; entry: LibraryUrl };

// Rows of the current page under the picker group they belong to. `group`
// is null outside the picker, and `total` counts the group on every page.
interface RowSection {
  group: 'linked' | 'library' | null;
  total: number;
  rows: LibraryRow[];
}

// Items per page, sized so a page roughly fits the screen.
const PAGE_SIZE = 12;
const MOBILE_PAGE_SIZE = 6;
const MOBILE_QUERY = '(max-width: 720px)';

// What the current page depends on.
// Picker tabs: the chatbot's saved sources, or the rest of the library.
type PickerTab = 'linked' | 'library';

interface PagingSource {
  view: LibraryView;
  tab: PickerTab | null;
  query: string;
  usedBy: Set<string>;
  pageSize: number;
  totalPages: number;
}

const EMPTY_SELECTION: SourceSelection = {
  fileIds: new Set(),
  urlIds: new Set(),
  courseKeys: new Set(),
};

// Whether any of `fields` contains `query` (already trimmed and lowercased).
// An empty query matches everything.
function matchesQuery(fields: string[], query: string): boolean {
  return fields.some((field) => field.toLowerCase().includes(query));
}

function rowChatbots(row: LibraryRow): LinkedChatbotInfo[] {
  switch (row.kind) {
    case 'file':
      return row.file.linked_chatbots;
    case 'connection':
      return row.connection.linked_chatbots;
    case 'url':
      return row.entry.linked_chatbots;
  }
}

export function rowKey(row: LibraryRow): string {
  switch (row.kind) {
    case 'file':
      return `file:${row.file.id}`;
    case 'connection':
      return `connection:${row.connection.id}`;
    case 'url':
      return `url:${row.entry.id}`;
  }
}

// Prefix of the translation keys of the dialog confirming a deletion.
function deleteConfirmKey(row: LibraryRow): string {
  switch (row.kind) {
    case 'file':
      return 'deleteFileConfirm';
    case 'connection':
      return 'deleteConnectionConfirm';
    case 'url':
      return 'deleteUrlConfirm';
  }
}

// A file name split before its last dot, the way the API keeps the
// extension on a rename: "a.tar.gz" gives "a.tar" and ".gz", and a name
// without extension (or starting with its only dot) keeps it whole.
export function splitExtension(filename: string): { stem: string; extension: string } {
  const dot = filename.lastIndexOf('.');
  if (dot <= 0 || dot === filename.length - 1) {
    return { stem: filename, extension: '' };
  }
  return { stem: filename.slice(0, dot), extension: filename.slice(dot) };
}

// The user's library of files, text entries, Moodle connections and web
// pages, with everything needed to manage them. It renders the "My library"
// dashboard tab when `picker` is null, and the source picker of a chatbot
// otherwise: rows then get a checkbox, every change of the selection is
// emitted through `selectedChange`, and new items are selected right away.
@Component({
  selector: 'app-library-browser',
  imports: [
    NgTemplateOutlet,
    TranslatePipe,
    MlangPipe,
    PluralKeyPipe,
    TextEntryDialogComponent,
    UrlAdderComponent,
    UrlCrawlDialogComponent,
    UrlFetchStatusComponent,
    LastRefreshedComponent,
    LinkedChatbotsComponent,
    ReindexConfirmDialogComponent,
    ConfirmDialogComponent,
    PaginationComponent,
    LibraryUrlBrowserComponent,
    MoodleConnectionDialogComponent,
    FilePreviewModalComponent,
    ModalDialogDirective,
    Menu,
    MenuContent,
    MenuItem,
    MenuTrigger,
    Tabs,
    TabList,
    Tab,
    TabPanel,
    TabContent,
    Combobox,
    ComboboxPopup,
    ComboboxWidget,
    Listbox,
    Option,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './library-browser.component.html',
  styleUrl: './library-browser.component.scss',
  host: {
    '[class.picker]': 'picker() !== null',
  },
})
export class LibraryBrowserComponent implements OnInit {
  private libraryService = inject(LibraryService);
  private translate = inject(TranslateService);
  private destroyRef = inject(DestroyRef);
  private injector = inject(Injector);

  picker = input.required<SourcePicker | null>();

  selectedChange = output<SourceSelection>();

  readonly unusedFilterId = UNUSED_FILTER_ID;
  readonly fileInputAccept = ACCEPTED_FILE_INPUT;
  readonly rowKey = rowKey;
  readonly deleteConfirmKey = deleteConfirmKey;
  readonly splitExtension = splitExtension;
  readonly fileKind = fileKind;

  // rail navigation
  selectedView = signal<LibraryView>('all');

  private isMobile = mediaQuerySignal(MOBILE_QUERY);

  // files and text entries
  files = signal<LibraryFile[]>([]);
  loadingFiles = signal(false);
  filesError = signal<string | null>(null);
  isUploading = signal(false);
  isDraggingFiles = signal(false);
  uploadFailures = signal<LibraryUploadFailure[]>([]);
  // set by the first file list; the sum of the file sizes may not exceed it
  storageLimit = signal<number | null>(null);
  // file whose name is being edited inline in its row
  renamingFileId = signal<string | null>(null);
  private renameInput = viewChild<ElementRef<HTMLInputElement>>('renameInput');

  // web pages
  urls = signal<LibraryUrl[]>([]);
  // set by the web page list: the user's crawl caps and page budgets
  urlLimits = signal<UrlLimits | null>(null);
  // set by the web page list: false when the server has web pages turned
  // off, which hides adding, fetching and crawl settings; false until the
  // list loads, so nothing offers to add a page before it is known
  urlsEnabled = signal(false);
  // with web pages turned off, the view stays for the pages already stored,
  // so they can still be read, unlinked and deleted
  showUrlsRail = computed(() => this.urlsEnabled() || this.urls().length > 0);
  loadingUrls = signal(false);
  urlsError = signal<string | null>(null);
  refetchingUrlIds = signal<Set<string>>(new Set());
  // entry whose crawl depth and page cap are being edited
  editingUrlCrawl = signal<LibraryUrl | null>(null);
  urlCrawlSaving = signal(false);
  urlCrawlError = signal<string | null>(null);
  urlDialogOpen = signal(false);
  readonly urlDialogTitleId = inject(_IdGenerator).getId('library-url-dialog-title-');
  // entry whose fetched pages are open in the browser, read from urls() so
  // the list polled during a fetch stays current
  browsedUrlId = signal<string | null>(null);
  browsedUrl = computed(
    () => this.urls().find((entry) => entry.id === this.browsedUrlId()) ?? null
  );
  private urlWatch: Subscription | null = null;

  // Moodle connections
  connections = signal<MoodleConnection[]>([]);
  loadingConnections = signal(false);
  connectionsError = signal<string | null>(null);
  syncingConnectionIds = signal<Set<string>>(new Set());
  private connectionWatch: Subscription | null = null;
  // add/edit-connection dialog; editingConnection is null when adding
  connectionDialogOpen = signal(false);
  editingConnection = signal<MoodleConnection | null>(null);

  // chatbots whose sync the last refresh of a Moodle connection or web page
  // started, or could not start
  syncNotice = signal<LinkedChatbotsSync | null>(null);
  // action waiting for the user to confirm the chatbot update it starts
  pendingReindex = signal<PendingReindex | null>(null);
  // deletion waiting for the user to confirm it
  pendingDelete = signal<LibraryRow | null>(null);
  // file shown in the preview modal, null when closed
  previewedFile = signal<FilePreview | null>(null);

  // text entry dialog
  textDialogOpen = signal(false);
  textDialogMode = signal<'create' | 'edit'>('create');
  textDialogLoading = signal(false);
  textDialogInitialTitle = signal('');
  textDialogInitialContent = signal('');
  textDialogResetToken = signal(0);
  textDialogError = signal<string | null>(null);
  editingFileId = signal<string | null>(null);

  // search box, matched against item names (case-insensitive)
  searchQuery = signal('');
  private normalizedQuery = computed(() =>
    this.searchQuery().trim().toLowerCase()
  );

  // "used by" filter: chatbot ids, or UNUSED_FILTER_ID
  usedByFilter = signal<Set<string>>(new Set());
  usedByValues = computed(() => [...this.usedByFilter()]);
  // names both the "used by" combobox and its listbox
  readonly usedByLabelId = inject(_IdGenerator).getId('library-used-by-label-');

  private fileInput = viewChild.required<ElementRef<HTMLInputElement>>('fileInput');

  // ------------------------------------------------------------------
  // Picker state
  // ------------------------------------------------------------------

  selected = linkedSignal<SourceSelection>(() =>
    copySelection(this.picker()?.linked ?? EMPTY_SELECTION)
  );

  private linkedConnectionIds = computed(
    () =>
      new Set(
        [...(this.picker()?.linked.courseKeys ?? [])].map(courseKeyConnection)
      )
  );

  // courses are fetched when their connection is first opened
  courses = signal<ReadonlyMap<string, LibraryCourse[]>>(new Map());
  loadingCourseIds = signal<Set<string>>(new Set());
  // connections opened onto their courses; all start folded
  expandedConnectionIds = signal<Set<string>>(new Set());

  // ------------------------------------------------------------------
  // Lists
  // ------------------------------------------------------------------

  regularFiles = computed(() => this.files().filter((f) => !f.is_free_text));
  textEntries = computed(() => this.files().filter((f) => f.is_free_text));

  private viewFiles = computed<LibraryFile[]>(() => {
    switch (this.selectedView()) {
      case 'all':
        return this.files();
      case 'files':
        return this.regularFiles();
      case 'text':
        return this.textEntries();
      case 'moodle':
      case 'urls':
        return [];
    }
  });

  showFiles = computed(() => {
    const view = this.selectedView();
    return view === 'all' || view === 'files' || view === 'text';
  });

  showConnections = computed(() => {
    const view = this.selectedView();
    return view === 'all' || view === 'moodle';
  });

  showUrls = computed(() => {
    const view = this.selectedView();
    return view === 'all' || view === 'urls';
  });

  // Items of the selected view, before search and filters.
  private viewRows = computed<LibraryRow[]>(() => [
    ...this.viewFiles().map((file): LibraryRow => ({ kind: 'file', file })),
    ...(this.showConnections() ? this.connections() : []).map(
      (connection): LibraryRow => ({ kind: 'connection', connection })
    ),
    ...(this.showUrls() ? this.urls() : []).map(
      (entry): LibraryRow => ({ kind: 'url', entry })
    ),
  ]);

  viewCount = computed(() => this.viewRows().length);

  // Courses of each connection matching the search, the linked ones first.
  // A connection whose name matches keeps all its courses.
  visibleCourses = computed<ReadonlyMap<string, LibraryCourse[]>>(() => {
    const query = this.normalizedQuery();
    const linked = this.picker()?.linked.courseKeys ?? new Set<string>();
    const result = new Map<string, LibraryCourse[]>();
    for (const connection of this.connections()) {
      const courses = this.courses().get(connection.id) ?? [];
      const matching = matchesQuery(
        [connection.name, connection.domain],
        query
      )
        ? courses
        : courses.filter((course) => matchesQuery([course.course_name], query));
      const isLinked = (course: LibraryCourse): boolean =>
        linked.has(courseKey(connection.id, course.course_id));
      result.set(connection.id, [
        ...matching.filter(isLinked),
        ...matching.filter((course) => !isLinked(course)),
      ]);
    }
    return result;
  });

  // Items of the selected view that match the search and filters; in the
  // picker, the chatbot's sources come first.
  private visibleRows = computed<LibraryRow[]>(() => {
    const query = this.normalizedQuery();
    const rows = this.viewRows().filter(
      (row) => this.rowMatchesSearch(row, query) && this.rowMatchesUsedBy(row)
    );
    if (this.picker() === null) return rows;
    return [
      ...rows.filter((row) => this.isRowLinked(row)),
      ...rows.filter((row) => !this.isRowLinked(row)),
    ];
  });

  visibleCount = computed(() => this.visibleRows().length);

  // Picker tabs. Counts follow the view, search and filter, so matches in the
  // other tab show. A ticked or unticked row stays in its tab until saved
  // (linked = saved on the chatbot), so nothing jumps away under the cursor.
  pickerTab = signal<PickerTab>('linked');
  readonly pickerTabs: { id: PickerTab; label: string }[] = [
    { id: 'linked', label: 'library.linkedToChatbot' },
    { id: 'library', label: 'library.fromYourLibrary' },
  ];
  tabTotals = computed(() => {
    const linked = this.visibleRows().filter((row) => this.isRowLinked(row)).length;
    return { linked, library: this.visibleCount() - linked };
  });
  // the chosen tab, or the other one when the chosen one has nothing to show
  activeTab = computed<PickerTab | null>(() => {
    if (this.picker() === null) return null;
    const tab = this.pickerTab();
    const other: PickerTab = tab === 'linked' ? 'library' : 'linked';
    const totals = this.tabTotals();
    return totals[tab] === 0 && totals[other] > 0 ? other : tab;
  });
  // the active tab while the picker tabs are shown (the view has items)
  shownPickerTab = computed<PickerTab | null>(() => (this.viewCount() > 0 ? this.activeTab() : null));
  // rows listed: the active tab's in the picker, all of them otherwise
  private listRows = computed<LibraryRow[]>(() => {
    const tab = this.activeTab();
    const rows = this.visibleRows();
    if (tab === null) return rows;
    return rows.filter((row) => this.isRowLinked(row) === (tab === 'linked'));
  });

  totalItemCount = computed(
    () => this.files().length + this.connections().length + this.urls().length
  );

  totalFileSize = computed(() =>
    this.files().reduce((sum, file) => sum + file.size, 0)
  );

  pageSize = computed(() => (this.isMobile() ? MOBILE_PAGE_SIZE : PAGE_SIZE));

  totalPages = computed(() =>
    Math.ceil(this.listRows().length / this.pageSize())
  );

  // Back to page 1 when the view, search, filter or page size changes.
  // Otherwise the page stays, pulled back when deletions leave it past the
  // last page.
  currentPage = linkedSignal<PagingSource, number>({
    source: () => ({
      view: this.selectedView(),
      tab: this.activeTab(),
      query: this.normalizedQuery(),
      usedBy: this.usedByFilter(),
      pageSize: this.pageSize(),
      totalPages: this.totalPages(),
    }),
    computation: (next, previous) => {
      if (!previous) return 1;
      const sameList =
        previous.source.view === next.view &&
        previous.source.tab === next.tab &&
        previous.source.query === next.query &&
        previous.source.usedBy === next.usedBy &&
        previous.source.pageSize === next.pageSize;
      return sameList ? Math.min(previous.value, Math.max(next.totalPages, 1)) : 1;
    },
  });

  pagedSections = computed<RowSection[]>(() => {
    const rows = this.listRows();
    const start = (this.currentPage() - 1) * this.pageSize();
    const pageRows = rows.slice(start, start + this.pageSize());
    return [{ group: this.activeTab(), total: rows.length, rows: pageRows }];
  });

  panelLoading = computed(
    () =>
      (this.showFiles() && this.loadingFiles()) ||
      (this.showConnections() && this.loadingConnections()) ||
      (this.showUrls() && this.loadingUrls())
  );

  panelTitleKey = computed(() => {
    switch (this.selectedView()) {
      case 'all':
        return 'library.allSources';
      case 'files':
        return 'library.myFiles';
      case 'text':
        return 'library.textEntries';
      case 'moodle':
        return 'library.moodleConnections';
      case 'urls':
        return 'library.urls';
    }
  });

  emptyMessageKey = computed(() => {
    switch (this.selectedView()) {
      case 'all':
        return 'library.emptyLibrary';
      case 'files':
        return 'library.emptyFiles';
      case 'text':
        return 'library.emptyTextEntries';
      case 'moodle':
        return 'library.emptyConnections';
      case 'urls':
        return 'library.emptyUrls';
    }
  });

  // ------------------------------------------------------------------
  // "Used by" filter
  // ------------------------------------------------------------------

  // Chatbots using the selected view's items, with how many items each uses.
  usedByOptions = computed<UsedByOption[]>(() => {
    const counts = new Map<string, UsedByOption>();
    for (const row of this.viewRows()) {
      for (const chatbot of this.otherChatbots(rowChatbots(row))) {
        const option = counts.get(chatbot.id) ?? {
          id: chatbot.id,
          name: chatbot.name,
          count: 0,
        };
        counts.set(chatbot.id, { ...option, count: option.count + 1 });
      }
    }
    return Array.from(counts.values()).sort((a, b) =>
      a.name.localeCompare(b.name)
    );
  });

  unusedCount = computed(
    () =>
      this.viewRows().filter(
        (row) => this.otherChatbots(rowChatbots(row)).length === 0
      ).length
  );

  selectedUsedByNames = computed<string[]>(() => {
    const wanted = this.usedByFilter();
    return this.usedByOptions()
      .filter((option) => wanted.has(option.id))
      .map((option) => option.name);
  });

  // Human-readable list of the active "used by" choices for the filter line.
  filterSummaryNames = computed(() => {
    const names = [...this.selectedUsedByNames()];
    if (this.usedByFilter().has(UNUSED_FILTER_ID)) {
      names.push(this.translate.instant(this.unusedLabelKey()));
    }
    return names.join(', ');
  });

  unusedLabelKey = computed(() =>
    this.picker() === null ? 'library.notUsed' : 'library.notUsedElsewhere'
  );

  // ------------------------------------------------------------------
  // Picker summaries
  // ------------------------------------------------------------------

  selectedUrlPages = computed(() =>
    this.urls()
      .filter((entry) => this.selected().urlIds.has(entry.id))
      .reduce((sum, entry) => sum + urlPageBudget(entry), 0)
  );

  // Views whose selection differs from what the chatbot uses.
  changedViews = computed<Set<LibraryView>>(() => {
    const picker = this.picker();
    const changed = new Set<LibraryView>();
    if (picker === null) return changed;
    const selected = this.selected();
    const fileChanged = (file: LibraryFile): boolean =>
      picker.linked.fileIds.has(file.id) !== selected.fileIds.has(file.id);
    if (this.regularFiles().some(fileChanged)) changed.add('files');
    if (this.textEntries().some(fileChanged)) changed.add('text');
    if (!sameIds(picker.linked.courseKeys, selected.courseKeys)) {
      changed.add('moodle');
    }
    if (!sameIds(picker.linked.urlIds, selected.urlIds)) changed.add('urls');
    if (changed.size > 0) changed.add('all');
    return changed;
  });

  // Visible files not yet selected, for "select all".
  selectableVisibleFileIds = computed(() =>
    this.visibleRows()
      .flatMap((row) => (row.kind === 'file' ? [row.file.id] : []))
      .filter((id) => !this.selected().fileIds.has(id))
  );

  // The linked tab hides the "used by" filter, so it drops any set there.
  selectTab(tab: PickerTab): void {
    this.pickerTab.set(tab);
    if (tab === 'linked') this.clearUsedBy();
  }

  // The picker tabs report the selected tab by its value.
  onPickerTab(value: string | undefined): void {
    if (value !== 'linked' && value !== 'library') {
      throw new Error(`Library picker: unknown tab "${value}"`);
    }
    this.selectTab(value);
  }

  ngOnInit(): void {
    this.loadFiles();
    this.loadConnections();
    this.loadUrls();
    // the linked connections' courses are fetched upfront so a search finds them
    for (const connectionId of this.linkedConnectionIds()) {
      this.loadCourses(connectionId);
    }
  }

  selectView(view: LibraryView): void {
    this.selectedView.set(view);
  }

  // Chatbots using an item, without the one the picker selects for.
  otherChatbots(linked: LinkedChatbotInfo[]): LinkedChatbotInfo[] {
    const chatbotId = this.picker()?.chatbotId;
    return linked.filter((chatbot) => chatbot.id !== chatbotId);
  }

  // In the picker: the item is saved on the chatbot being edited and on no
  // other one (deleting it is blocked until it's unlinked and saved).
  onlyThisChatbot(linked: LinkedChatbotInfo[]): boolean {
    return (
      !!this.picker() &&
      linked.length > 0 &&
      this.otherChatbots(linked).length === 0
    );
  }

  private rowMatchesSearch(row: LibraryRow, query: string): boolean {
    switch (row.kind) {
      case 'file':
        return matchesQuery([row.file.filename], query);
      case 'connection':
        return (
          matchesQuery([row.connection.name, row.connection.domain], query) ||
          (this.visibleCourses().get(row.connection.id) ?? []).length > 0
        );
      case 'url':
        return matchesQuery([this.urlName(row.entry), row.entry.url], query);
    }
  }

  private rowMatchesUsedBy(row: LibraryRow): boolean {
    const wanted = this.usedByFilter();
    if (wanted.size === 0) return true;
    const others = this.otherChatbots(rowChatbots(row));
    if (wanted.has(UNUSED_FILTER_ID) && others.length === 0) return true;
    return others.some((chatbot) => wanted.has(chatbot.id));
  }

  // Whether the picker's chatbot used the row when the picker opened.
  private isRowLinked(row: LibraryRow): boolean {
    const linked = this.picker()?.linked ?? EMPTY_SELECTION;
    switch (row.kind) {
      case 'file':
        return linked.fileIds.has(row.file.id);
      case 'connection':
        return this.linkedConnectionIds().has(row.connection.id);
      case 'url':
        return linked.urlIds.has(row.entry.id);
    }
  }

  // "Add source" menu of the all-sources view: picks the type to add. The
  // menu closes itself and puts focus back on its button, where a dialog
  // opened from an item returns focus when it closes.
  onAddMenuItem(value: string): void {
    switch (value) {
      case 'files':
        this.fileInput().nativeElement.click();
        return;
      case 'text':
        this.openCreateTextDialog();
        return;
      case 'moodle':
        this.openConnectionDialog(null);
        return;
      case 'urls':
        this.urlDialogOpen.set(true);
        return;
      default:
        throw new Error(`Library add menu: unknown item "${value}"`);
    }
  }

  // The "used by" listbox reports every ticked option at once.
  setUsedBy(ids: string[]): void {
    this.usedByFilter.set(new Set(ids));
  }

  clearUsedBy(): void {
    this.usedByFilter.set(new Set());
  }

  // ------------------------------------------------------------------
  // Picker selection
  // ------------------------------------------------------------------

  private setSelected(next: SourceSelection): void {
    this.selected.set(next);
    this.selectedChange.emit(next);
  }

  fileChange(file: LibraryFile): SelectionChange {
    return selectionChange(
      this.picker()?.linked.fileIds ?? new Set(),
      this.selected().fileIds,
      file.id
    );
  }

  urlChange(entry: LibraryUrl): SelectionChange {
    return selectionChange(
      this.picker()?.linked.urlIds ?? new Set(),
      this.selected().urlIds,
      entry.id
    );
  }

  courseChange(connectionId: string, course: LibraryCourse): SelectionChange {
    return selectionChange(
      this.picker()?.linked.courseKeys ?? new Set(),
      this.selected().courseKeys,
      courseKey(connectionId, course.course_id)
    );
  }

  toggleFile(fileId: string): void {
    const selected = this.selected();
    this.setSelected({ ...selected, fileIds: toggledId(selected.fileIds, fileId) });
  }

  selectAllVisibleFiles(): void {
    const selected = this.selected();
    this.setSelected({
      ...selected,
      fileIds: new Set([...selected.fileIds, ...this.selectableVisibleFileIds()]),
    });
  }

  toggleUrl(urlId: string): void {
    const selected = this.selected();
    this.setSelected({ ...selected, urlIds: toggledId(selected.urlIds, urlId) });
  }

  // Whether selecting the page would push the chatbot past its page budget.
  urlOverBudget(entry: LibraryUrl): boolean {
    const limits = this.urlLimits();
    if (limits === null) {
      throw new Error('Web page limits are read before the web page list loaded');
    }
    return (
      !this.selected().urlIds.has(entry.id) &&
      this.selectedUrlPages() + urlPageBudget(entry) > limits.chatbot_pages
    );
  }

  toggleCourse(connectionId: string, course: LibraryCourse): void {
    const selected = this.selected();
    this.setSelected({
      ...selected,
      courseKeys: toggledId(
        selected.courseKeys,
        courseKey(connectionId, course.course_id)
      ),
    });
  }

  allCoursesSelected(connectionId: string): boolean {
    const visible = this.visibleCourses().get(connectionId) ?? [];
    return (
      visible.length > 0 &&
      visible.every((course) =>
        this.selected().courseKeys.has(courseKey(connectionId, course.course_id))
      )
    );
  }

  // Selects every visible course of the connection, or clears them when all
  // are selected already.
  toggleAllCourses(connectionId: string): void {
    const keys = (this.visibleCourses().get(connectionId) ?? []).map((course) =>
      courseKey(connectionId, course.course_id)
    );
    const allSelected = this.allCoursesSelected(connectionId);
    const courseKeys = new Set(this.selected().courseKeys);
    for (const key of keys) {
      if (allSelected) {
        courseKeys.delete(key);
      } else {
        courseKeys.add(key);
      }
    }
    this.setSelected({ ...this.selected(), courseKeys });
  }

  // New items are selected right away in the picker.
  private selectNewFiles(fileIds: string[]): void {
    if (this.picker() === null) return;
    const selected = this.selected();
    this.setSelected({
      ...selected,
      fileIds: new Set([...selected.fileIds, ...fileIds]),
    });
  }

  // A deleted item leaves the picker's selection.
  private deselectRow(row: LibraryRow): void {
    if (this.picker() === null) return;
    const selected = this.selected();
    switch (row.kind) {
      case 'file':
        if (!selected.fileIds.has(row.file.id)) return;
        this.setSelected({
          ...selected,
          fileIds: withoutId(selected.fileIds, row.file.id),
        });
        return;
      case 'url':
        if (!selected.urlIds.has(row.entry.id)) return;
        this.setSelected({
          ...selected,
          urlIds: withoutId(selected.urlIds, row.entry.id),
        });
        return;
      case 'connection': {
        const courseKeys = new Set(
          [...selected.courseKeys].filter(
            (key) => courseKeyConnection(key) !== row.connection.id
          )
        );
        if (courseKeys.size === selected.courseKeys.size) return;
        this.setSelected({ ...selected, courseKeys });
        return;
      }
    }
  }

  // ------------------------------------------------------------------
  // Files
  // ------------------------------------------------------------------

  loadFiles(): void {
    this.loadingFiles.set(true);
    this.filesError.set(null);
    this.libraryService.listFiles().subscribe({
      next: (res) => {
        this.files.set(res.files);
        this.storageLimit.set(res.storage_limit_bytes);
        this.loadingFiles.set(false);
      },
      error: (err) => {
        console.error('Error loading library files:', err);
        this.filesError.set(this.translate.instant('library.loadFilesError'));
        this.loadingFiles.set(false);
      },
    });
  }

  // Files can be dropped anywhere on the panel of a view listing files.
  onFilesDragOver(event: DragEvent): void {
    if (!this.showFiles()) return;
    event.preventDefault();
    event.stopPropagation();
    this.isDraggingFiles.set(true);
  }

  onFilesDragLeave(event: DragEvent): void {
    event.preventDefault();
    event.stopPropagation();
    // moving over a row inside the panel also fires dragleave on the panel
    const panel = event.currentTarget as HTMLElement;
    if (event.relatedTarget instanceof Node && panel.contains(event.relatedTarget)) {
      return;
    }
    this.isDraggingFiles.set(false);
  }

  onFilesDrop(event: DragEvent): void {
    if (!this.showFiles()) return;
    event.preventDefault();
    event.stopPropagation();
    this.isDraggingFiles.set(false);

    const droppedFiles = event.dataTransfer?.files;
    if (droppedFiles) {
      this.uploadFiles(Array.from(droppedFiles));
    }
  }

  onFilesSelected(event: Event): void {
    const inputEl = event.target as HTMLInputElement;
    if (inputEl.files) {
      this.uploadFiles(Array.from(inputEl.files));
      inputEl.value = '';
    }
  }

  private uploadFiles(selectedFiles: File[]): void {
    const { valid, rejected } = checkUploads(selectedFiles, {
      unsupportedType: this.translate.instant('library.unsupportedType'),
      fileTooLarge: this.translate.instant('library.fileTooLarge'),
    });

    this.uploadFailures.set(rejected);
    if (valid.length === 0) return;

    this.isUploading.set(true);
    this.libraryService.uploadFiles(valid).subscribe({
      next: (result) => {
        this.files.update((files) => [...result.uploaded, ...files]);
        this.selectNewFiles(result.uploaded.map((file) => file.id));
        this.uploadFailures.update((failures) => [
          ...failures,
          ...result.failed.map((failure) => ({
            ...failure,
            error: failure.error_code
              ? this.translate.instant(UPLOAD_ERROR_KEYS[failure.error_code])
              : failure.error,
          })),
        ]);
        this.isUploading.set(false);
      },
      error: (err) => {
        console.error('Error uploading files:', err);
        this.filesError.set(this.translate.instant('library.uploadError'));
        this.isUploading.set(false);
      },
    });
  }

  openFile(file: LibraryFile): void {
    this.previewedFile.set({
      fileName: file.filename,
      url: this.libraryService.getFileDownloadPath(file.id),
    });
  }

  toggleKnowledgeOnly(file: LibraryFile): void {
    this.filesError.set(null);
    this.libraryService.setKnowledgeOnly(file.id, !file.knowledge_only).subscribe({
      next: (updated) => {
        this.files.update((files) =>
          files.map((f) => (f.id === updated.id ? updated : f))
        );
      },
      error: (err) => {
        console.error('Error updating knowledge only:', err);
        this.filesError.set(this.translate.instant('library.knowledgeOnlyError'));
      },
    });
  }

  startRename(file: LibraryFile): void {
    this.renamingFileId.set(file.id);
    afterNextRender(
      () => {
        const field = this.renameInput()?.nativeElement;
        field?.focus();
        field?.select();
      },
      { injector: this.injector }
    );
  }

  cancelRename(event: Event): void {
    // keep Escape from also closing the source picker modal
    event.stopPropagation();
    this.renamingFileId.set(null);
  }

  saveRename(file: LibraryFile, name: string): void {
    // the input can blur after Enter or Escape already closed it
    if (this.renamingFileId() !== file.id) return;
    this.renamingFileId.set(null);
    const newName = name.trim();
    if (!newName || newName === splitExtension(file.filename).stem) return;

    this.filesError.set(null);
    this.libraryService.renameFile(file.id, newName).subscribe({
      next: (updated) => {
        this.files.update((files) =>
          files.map((f) => (f.id === updated.id ? updated : f))
        );
      },
      error: (err) => {
        console.error('Error renaming file:', err);
        this.filesError.set(this.translate.instant('library.renameError'));
      },
    });
  }

  // ------------------------------------------------------------------
  // Text entries
  // ------------------------------------------------------------------

  openCreateTextDialog(): void {
    this.editingFileId.set(null);
    this.textDialogMode.set('create');
    this.textDialogInitialTitle.set('');
    this.textDialogInitialContent.set('');
    this.textDialogLoading.set(false);
    this.textDialogResetToken.update((v) => v + 1);
    this.textDialogError.set(null);
    this.textDialogOpen.set(true);
  }

  openEditTextDialog(file: LibraryFile): void {
    this.editingFileId.set(file.id);
    this.textDialogMode.set('edit');
    this.textDialogInitialTitle.set('');
    this.textDialogInitialContent.set('');
    this.textDialogLoading.set(true);
    this.textDialogResetToken.update((v) => v + 1);
    this.textDialogError.set(null);
    this.textDialogOpen.set(true);

    this.libraryService.getTextEntry(file.id).subscribe({
      next: (res) => {
        this.textDialogInitialTitle.set(res.title);
        this.textDialogInitialContent.set(res.content);
        this.textDialogResetToken.update((v) => v + 1);
        this.textDialogLoading.set(false);
      },
      error: (err) => {
        console.error('Failed to load text entry:', err);
        this.textDialogLoading.set(false);
        this.textDialogOpen.set(false);
        this.filesError.set(this.translate.instant('library.loadTextError'));
      },
    });
  }

  closeTextDialog(): void {
    this.textDialogError.set(null);
    this.textDialogOpen.set(false);
    this.editingFileId.set(null);
  }

  // Editing a text entry updates every chatbot using it, so ask first when
  // there is one.
  onTextDialogSave(event: TextEntrySaveEvent): void {
    const editingId = this.editingFileId();
    const linked = editingId
      ? (this.files().find((f) => f.id === editingId)?.linked_chatbots ?? [])
      : [];
    this.confirmIfLinked(linked, () => this.persistTextEntry(event));
  }

  private persistTextEntry(event: TextEntrySaveEvent): void {
    const editingId = this.editingFileId();
    this.textDialogError.set(null);
    this.textDialogLoading.set(true);

    if (editingId) {
      this.libraryService
        .updateTextEntry(editingId, event.title, event.content)
        .subscribe({
          next: (res) => {
            this.files.update((files) =>
              files.map((f) =>
                f.id === editingId
                  ? { ...f, filename: res.title, size: event.content.length }
                  : f
              )
            );
            this.textDialogLoading.set(false);
            this.closeTextDialog();
          },
          error: (err: HttpErrorResponse) => {
            console.error('Failed to update text entry:', err);
            this.textDialogLoading.set(false);
            this.textDialogError.set(this.textEntryErrorMessage(err));
          },
        });
    } else {
      this.libraryService.createTextEntry(event.title, event.content).subscribe({
        next: (created) => {
          this.files.update((files) => [created, ...files]);
          this.selectNewFiles([created.id]);
          this.textDialogLoading.set(false);
          this.closeTextDialog();
        },
        error: (err: HttpErrorResponse) => {
          console.error('Failed to create text entry:', err);
          this.textDialogLoading.set(false);
          this.textDialogError.set(this.textEntryErrorMessage(err));
        },
      });
    }
  }

  // A text entry that would overflow the library storage is refused with
  // an upload error code; any other failure gets the generic message.
  private textEntryErrorMessage(err: HttpErrorResponse): string {
    const code = err.error?.detail?.error_code as LibraryUploadErrorCode | undefined;
    return this.translate.instant(
      code ? UPLOAD_ERROR_KEYS[code] : 'library.saveTextError'
    );
  }

  // ------------------------------------------------------------------
  // Chatbot updates and deletions
  // ------------------------------------------------------------------

  runPendingReindex(pending: PendingReindex): void {
    this.pendingReindex.set(null);
    pending.run();
  }

  // Runs `action` right away when no chatbot uses the item; otherwise asks
  // first, since the action updates those chatbots.
  private confirmIfLinked(linked: LinkedChatbotInfo[], action: () => void): void {
    if (linked.length === 0) {
      action();
      return;
    }
    this.pendingReindex.set({
      chatbotNames: linked.map((chatbot) => chatbot.name),
      run: action,
    });
  }

  private rowError(row: LibraryRow): WritableSignal<string | null> {
    switch (row.kind) {
      case 'file':
        return this.filesError;
      case 'connection':
        return this.connectionsError;
      case 'url':
        return this.urlsError;
    }
  }

  // Items used by a chatbot cannot be deleted; the others ask first.
  confirmDelete(row: LibraryRow): void {
    const linked = rowChatbots(row);
    if (linked.length > 0) {
      this.rowError(row).set(
        this.translate.instant('library.deleteBlocked', {
          names: linked.map((chatbot) => chatbot.name).join(', '),
        })
      );
      return;
    }
    this.pendingDelete.set(row);
  }

  private deleteRequest(row: LibraryRow): Observable<unknown> {
    switch (row.kind) {
      case 'file':
        return this.libraryService.deleteFile(row.file.id);
      case 'connection':
        return this.libraryService.deleteMoodleConnection(row.connection.id);
      case 'url':
        return this.libraryService.deleteUrl(row.entry.id);
    }
  }

  private removeRow(row: LibraryRow): void {
    switch (row.kind) {
      case 'file':
        this.files.update((files) => files.filter((f) => f.id !== row.file.id));
        break;
      case 'connection':
        this.connections.update((connections) =>
          connections.filter((c) => c.id !== row.connection.id)
        );
        break;
      case 'url':
        this.urls.update((urls) => urls.filter((u) => u.id !== row.entry.id));
        break;
    }
    this.deselectRow(row);
  }

  deleteRow(row: LibraryRow): void {
    this.pendingDelete.set(null);
    const error = this.rowError(row);
    error.set(null);
    this.deleteRequest(row).subscribe({
      next: () => this.removeRow(row),
      error: (err: HttpErrorResponse) => {
        console.error('Error deleting library item:', err);
        const detail = err.error?.detail as
          | LinkedDeletionErrorDetail
          | string
          | undefined;
        error.set(
          detail && typeof detail === 'object' && detail.linked_chatbots
            ? this.translate.instant('library.deleteBlocked', {
                names: detail.linked_chatbots.join(', '),
              })
            : this.translate.instant('library.deleteError')
        );
      },
    });
  }

  // ------------------------------------------------------------------
  // Moodle connections
  // ------------------------------------------------------------------

  // Loads the connections and keeps them current while one is synchronizing.
  loadConnections(): void {
    this.loadingConnections.set(true);
    this.connectionsError.set(null);
    this.connectionWatch?.unsubscribe();
    this.connectionWatch = this.libraryService
      .watchMoodleConnections()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.connections.set(res.connections);
          this.loadingConnections.set(false);
        },
        error: (err) => {
          console.error('Error loading Moodle connections:', err);
          this.connectionsError.set(
            this.translate.instant('library.loadConnectionsError')
          );
          this.loadingConnections.set(false);
        },
      });
  }

  // `connection` is null to add a new one.
  openConnectionDialog(connection: MoodleConnection | null): void {
    this.editingConnection.set(connection);
    this.connectionDialogOpen.set(true);
  }

  // A new connection starts its course sync, so the list is watched again.
  onConnectionSaved(): void {
    this.connectionDialogOpen.set(false);
    this.loadConnections();
  }

  syncConnection(connection: MoodleConnection): void {
    this.confirmIfLinked(connection.linked_chatbots, () =>
      this.startConnectionSync(connection)
    );
  }

  private startConnectionSync(connection: MoodleConnection): void {
    this.syncingConnectionIds.update((ids) => new Set(ids).add(connection.id));
    this.syncNotice.set(null);
    this.libraryService.syncMoodleConnection(connection.id).subscribe({
      next: (sync) => {
        this.finishSyncing(connection.id);
        this.syncNotice.set(sync);
        this.loadConnections();
      },
      error: (err) => {
        console.error('Failed to sync Moodle connection:', err);
        this.finishSyncing(connection.id);
        this.connectionsError.set(this.translate.instant('library.syncError'));
      },
    });
  }

  private finishSyncing(connectionId: string): void {
    this.syncingConnectionIds.update((ids) => withoutId(ids, connectionId));
  }

  // Opens or folds the connection's courses in the picker.
  toggleConnection(connectionId: string): void {
    this.expandedConnectionIds.update((ids) => toggledId(ids, connectionId));
    if (!this.courses().has(connectionId)) {
      this.loadCourses(connectionId);
    }
  }

  private loadCourses(connectionId: string): void {
    if (this.loadingCourseIds().has(connectionId)) return;
    this.loadingCourseIds.update((ids) => new Set(ids).add(connectionId));
    this.libraryService.getMoodleCourses(connectionId).subscribe({
      next: (res) => {
        this.setCourses(connectionId, res.courses);
        this.loadingCourseIds.update((ids) => withoutId(ids, connectionId));
      },
      error: (err) => {
        console.error('Error loading Moodle courses:', err);
        this.connectionsError.set(
          err.error?.detail || this.translate.instant('library.pickerCoursesError')
        );
        this.loadingCourseIds.update((ids) => withoutId(ids, connectionId));
      },
    });
  }

  private setCourses(connectionId: string, courses: LibraryCourse[]): void {
    this.courses.update((all) => new Map(all).set(connectionId, courses));
  }

  // ------------------------------------------------------------------
  // Web pages
  // ------------------------------------------------------------------

  // Loads the web pages and keeps them current while one is being fetched.
  loadUrls(): void {
    this.loadingUrls.set(true);
    this.urlsError.set(null);
    this.urlWatch?.unsubscribe();
    this.urlWatch = this.libraryService
      .watchUrls()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (res) => {
          this.urls.set(res.urls);
          this.urlLimits.set(res.limits);
          this.urlsEnabled.set(res.enabled);
          this.loadingUrls.set(false);
        },
        error: (err) => {
          console.error('Error loading library web pages:', err);
          this.urlsError.set(this.translate.instant('library.loadUrlsError'));
          this.loadingUrls.set(false);
        },
      });
  }

  // In the picker, new pages are selected while the chatbot's page budget
  // allows. The list is then watched until their fetch settles.
  onUrlsAdded(added: LibraryUrl[]): void {
    this.urls.update((urls) => [...added, ...urls]);
    if (this.picker() !== null) {
      for (const entry of added) {
        if (!this.urlOverBudget(entry)) {
          this.toggleUrl(entry.id);
        }
      }
    }
    this.loadUrls();
  }

  refetchUrl(entry: LibraryUrl): void {
    this.confirmIfLinked(entry.linked_chatbots, () => this.startUrlRefetch(entry));
  }

  private startUrlRefetch(entry: LibraryUrl): void {
    this.urlsError.set(null);
    this.refetchingUrlIds.update((ids) => new Set(ids).add(entry.id));
    this.syncNotice.set(null);
    this.libraryService.refetchUrl(entry.id).subscribe({
      next: (sync) => {
        this.refetchingUrlIds.update((ids) => withoutId(ids, entry.id));
        this.syncNotice.set(sync);
        this.loadUrls();
      },
      error: (err) => {
        console.error('Error fetching web page again:', err);
        this.urlsError.set(this.translate.instant('library.urlRefetchError'));
        this.refetchingUrlIds.update((ids) => withoutId(ids, entry.id));
      },
    });
  }

  openUrlCrawl(entry: LibraryUrl): void {
    this.urlCrawlError.set(null);
    this.editingUrlCrawl.set(entry);
  }

  // Settings over a page budget are refused in the dialog before any
  // confirmation; the API checks them again on save.
  onUrlCrawlSave(entry: LibraryUrl, event: UrlCrawlSaveEvent, limits: UrlLimits): void {
    const refusal = crawlBudgetRefusal(
      entry,
      event.crawlDepth,
      event.maxPages,
      this.urls(),
      limits
    );
    if (refusal) {
      this.urlCrawlError.set(this.budgetRefusalText(refusal));
      return;
    }
    this.urlCrawlError.set(null);
    this.confirmIfLinked(entry.linked_chatbots, () =>
      this.saveUrlCrawl(entry, event)
    );
  }

  // A page budget refusal from the API is translated from its code; any
  // other failure gets the generic message.
  private urlCrawlErrorText(err: HttpErrorResponse): string {
    const detail = err.error?.detail as UrlBudgetRefusal | string | undefined;
    if (
      typeof detail === 'object' &&
      (detail.code === URL_CHATBOT_BUDGET_EXCEEDED || detail.code === URL_LIBRARY_BUDGET_EXCEEDED)
    ) {
      return this.budgetRefusalText(detail);
    }
    return this.translate.instant('library.urlCrawlSaveError');
  }

  private budgetRefusalText(refusal: UrlBudgetRefusal): string {
    return refusal.code === URL_CHATBOT_BUDGET_EXCEEDED
      ? this.translate.instant('library.urlCrawlChatbotBudget', {
          max: refusal.max,
          chatbots: (refusal.chatbots ?? []).join(', '),
        })
      : this.translate.instant('library.urlCrawlLibraryBudget', { max: refusal.max });
  }

  // Saves the new crawl settings; the API then fetches the page again and
  // syncs the chatbots using it, as a refetch does.
  private saveUrlCrawl(entry: LibraryUrl, event: UrlCrawlSaveEvent): void {
    this.urlCrawlSaving.set(true);
    this.urlCrawlError.set(null);
    this.syncNotice.set(null);
    this.libraryService
      .updateUrlCrawl(entry.id, event.crawlDepth, event.maxPages)
      .subscribe({
        next: (sync) => {
          this.urlCrawlSaving.set(false);
          this.editingUrlCrawl.set(null);
          this.syncNotice.set(sync);
          this.loadUrls();
        },
        error: (err: HttpErrorResponse) => {
          console.error('Error updating web page crawl settings:', err);
          this.urlCrawlError.set(this.urlCrawlErrorText(err));
          this.urlCrawlSaving.set(false);
        },
      });
  }

  urlName(entry: LibraryUrl): string {
    return entry.title || entry.display_name;
  }

  openUrl(entry: LibraryUrl): void {
    window.open(entry.url, '_blank', 'noopener');
  }

  // ------------------------------------------------------------------
  // Helpers
  // ------------------------------------------------------------------

  formatFileSize(bytes: number): string {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const rounded = (unit: number) =>
      Math.round((bytes / Math.pow(k, unit)) * 100) / 100;
    let i = Math.floor(Math.log(bytes) / Math.log(k));
    // a value that rounds to 1024 reads as 1 of the next unit, so 1 GB
    // minus a few bytes shows 1 GB, not 1024 MB
    if (rounded(i) >= k && i < sizes.length - 1) {
      i += 1;
    }
    return rounded(i) + ' ' + sizes[i];
  }
}
