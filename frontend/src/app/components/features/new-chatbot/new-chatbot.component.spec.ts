import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Router, provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';
import { of } from 'rxjs';

import { NewChatbotComponent } from './new-chatbot.component';
import {
  ChatbotImportReport,
  ChatbotService,
  IMPORT_MAX_ARCHIVE_BYTES,
  ImportArchiveResult,
} from '../../../services/chatbot/chatbot.service';

const REPORT: ChatbotImportReport = {
  files_created: 41,
  files_reused: ['syllabus.pdf'],
  files_made_knowledge_only: ['exam-answers.pdf'],
  items_not_imported: 3,
  urls_created: 1,
  urls_reused_with_other_settings: [],
  schedule: 'imported',
  source_timezone_differs: false,
  reindex_started: true,
  reindex_error: null,
};

describe('NewChatbotComponent', () => {
  let component: NewChatbotComponent;
  let fixture: ComponentFixture<NewChatbotComponent>;
  let service: ChatbotService;

  function pickArchive(size: number): void {
    const file = new File([new Uint8Array(1)], 'bot.zip', { type: 'application/zip' });
    Object.defineProperty(file, 'size', { value: size });
    const input = document.createElement('input');
    Object.defineProperty(input, 'files', { value: [file] });
    component.onArchiveSelected({ target: input } as unknown as Event);
    fixture.detectChanges();
  }

  function importWith(result: ImportArchiveResult): HTMLElement {
    spyOn(service, 'importArchive').and.returnValue(of(result));
    component.importArchive();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [NewChatbotComponent],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
      ],
    })
    .compileComponents();

    fixture = TestBed.createComponent(NewChatbotComponent);
    component = fixture.componentInstance;
    service = TestBed.inject(ChatbotService);
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('offers the import on the first step', () => {
    const element = fixture.nativeElement as HTMLElement;
    const option = element.querySelector('.page-topbar-action') as HTMLButtonElement;

    option.click();
    fixture.detectChanges();

    expect(component.importMode()).toBeTrue();
    expect(element.querySelector('.import-card')).not.toBeNull();
    expect(element.querySelector('.wizard-progress')).toBeNull();
  });

  it('takes an archive dropped on the drop zone', () => {
    component.startImport();
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    const zone = element.querySelector('.import-picker') as HTMLElement;
    const transfer = new DataTransfer();
    transfer.items.add(new File([new Uint8Array(1)], 'dropped.zip', { type: 'application/zip' }));

    zone.dispatchEvent(new DragEvent('dragover', { dataTransfer: transfer, cancelable: true }));
    fixture.detectChanges();
    expect(zone.classList).toContain('dragging');

    const drop = new DragEvent('drop', { dataTransfer: transfer, cancelable: true });
    zone.dispatchEvent(drop);
    fixture.detectChanges();

    expect(drop.defaultPrevented).toBeTrue();
    expect(zone.classList).not.toContain('dragging');
    expect(component.archiveFile()?.name).toBe('dropped.zip');
    expect(component.canImport()).toBeTrue();
  });

  it('refuses an archive over the cap before uploading it', () => {
    component.startImport();
    const importSpy = spyOn(service, 'importArchive');

    pickArchive(IMPORT_MAX_ARCHIVE_BYTES + 1);
    component.importArchive();
    fixture.detectChanges();

    expect(importSpy).not.toHaveBeenCalled();
    expect(component.canImport()).toBeFalse();
    expect((fixture.nativeElement as HTMLElement).textContent).toContain(
      'chatbotArchive.errorCode.archive_too_large'
    );
  });

  it('shows a 413 from the server as too large', () => {
    component.startImport();
    pickArchive(1024);

    importWith({
      kind: 'tooLarge',
      sizeBytes: 1024,
      limitBytes: IMPORT_MAX_ARCHIVE_BYTES,
    });

    expect(component.archiveTooLarge()).not.toBeNull();
    expect((fixture.nativeElement as HTMLElement).textContent).toContain(
      'chatbotArchive.errorCode.archive_too_large'
    );
  });

  it('lists every problem of a refused archive', () => {
    component.startImport();
    pickArchive(1024);

    const element = importWith({
      kind: 'rejected',
      problems: [
        { item: 'files/tool.exe', reason: 'unsupported_type', detail: '.exe' },
        { item: 'chatbot.custom_persona', reason: 'invalid_field', detail: null },
      ],
    });

    const items = element.querySelectorAll('.import-card li');
    expect(items.length).toBe(2);
    expect(items[0].textContent).toContain('files/tool.exe');
    expect(items[0].textContent).toContain('chatbotArchive.problem.unsupported_type');
    expect(items[0].textContent).toContain('(.exe)');
    expect(items[1].textContent).toContain('chatbotArchive.problem.invalid_field');
  });

  it('shows the report and opens the new chatbot', () => {
    const router = TestBed.inject(Router);
    const navigate = spyOn(router, 'navigate');
    component.startImport();
    pickArchive(1024);

    const element = importWith({
      kind: 'created',
      response: { chatbot_id: 'cb-9', report: REPORT },
    });

    const report = element.querySelector('.import-report')?.textContent ?? '';
    expect(report).toContain('chatbotArchive.report.filesCreated');
    expect(report).toContain('chatbotArchive.report.filesReused');
    expect(report).toContain('chatbotArchive.report.filesMadeKnowledgeOnly');
    expect(report).toContain('chatbotArchive.report.scheduleImported');
    expect(element.textContent).toContain('chatbotArchive.report.reindexStarted');

    component.openImportedChatbot();
    expect(navigate).toHaveBeenCalledWith(['/chatbots', 'cb-9']);
  });

  it('notices when indexing could not start', () => {
    component.startImport();
    pickArchive(1024);

    const element = importWith({
      kind: 'created',
      response: {
        chatbot_id: 'cb-9',
        report: { ...REPORT, reindex_started: false, reindex_error: 'broker down' },
      },
    });

    expect(element.querySelector('[role="alert"]')?.textContent).toContain(
      'chatbotArchive.report.reindexFailed'
    );
  });
});
