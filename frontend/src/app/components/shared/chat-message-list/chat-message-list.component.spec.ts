import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideTranslateService } from '@ngx-translate/core';
import { provideMarkdown } from 'ngx-markdown';

import { ChatMessageListComponent } from './chat-message-list.component';
import { ChatMessage } from '../../../interfaces/chat-i';

describe('ChatMessageListComponent', () => {
  let component: ChatMessageListComponent;
  let fixture: ComponentFixture<ChatMessageListComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatMessageListComponent],
      providers: [
        provideHttpClient(),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
        provideMarkdown(),
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(ChatMessageListComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('messages', []);
    fixture.componentRef.setInput('avatarUrl', '/icons/avatar3.png');
    fixture.componentRef.setInput('previewUrl', (fileId: string | null) => `/preview/${fileId}`);
    fixture.detectChanges();
  });

  function setMessages(messages: ChatMessage[]): void {
    fixture.componentRef.setInput('messages', messages);
    fixture.detectChanges();
  }

  // Stands in for the SVG mermaid renders inside the markdown output.
  function renderDiagram(): SVGElement {
    setMessages([
      { id: 'assistant-1', role: 'assistant', content: 'diagram', timestamp: new Date() },
    ]);
    const markdown: HTMLElement = fixture.nativeElement.querySelector('markdown');
    markdown.innerHTML = '<div class="mermaid"><svg id="diagram-1"></svg></div>';
    return markdown.querySelector('svg')!;
  }

  it('zooms a diagram on click and restores it on the next click', () => {
    const svg = renderDiagram();

    svg.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    fixture.detectChanges();

    const overlay: HTMLElement = fixture.nativeElement.querySelector('.diagram-zoom');
    expect(overlay).toBeTruthy();
    expect(overlay.querySelector('.diagram-zoom-content svg#diagram-1')).toBeTruthy();
    // The diagram stays in the message, only a clone is enlarged.
    expect(fixture.nativeElement.querySelector('.mermaid svg')).toBeTruthy();

    overlay.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('.diagram-zoom')).toBeNull();
  });

  it('ignores clicks outside a diagram', () => {
    renderDiagram();
    const markdown: HTMLElement = fixture.nativeElement.querySelector('markdown');

    markdown.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('.diagram-zoom')).toBeNull();
  });

  // Stands in for the markdown output of a message citing source [3].
  function renderCitedMessage(content: string | undefined): HTMLElement {
    setMessages([
      {
        id: 'assistant-1',
        role: 'assistant',
        content: 'claim [3]',
        timestamp: new Date(),
        citations: [
          {
            id: 3,
            file_name: 'notes.pdf',
            file_id: 'f-3',
            score: 0.9,
            content,
            headings: ['Chapter 1', 'Scope'],
          },
        ],
      },
    ]);
    const markdown: HTMLElement = fixture.nativeElement.querySelector('markdown');
    markdown.innerHTML =
      '<p>claim <sup class="inline-citation" data-citation-id="3">1</sup></p>';
    return markdown.querySelector('.inline-citation')!;
  }

  it('shows the cited chunk on hover and hides it after the pointer leaves', fakeAsync(() => {
    const marker = renderCitedMessage('The original\npassage.');

    marker.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    fixture.detectChanges();

    tick();
    fixture.detectChanges();

    const tooltip: HTMLElement = fixture.nativeElement.querySelector('.citation-tooltip');
    expect(tooltip).toBeTruthy();
    expect(tooltip.querySelector('.citation-tooltip-id')!.textContent).toBe('1');
    expect(tooltip.querySelector('.citation-tooltip-file')!.textContent).toContain('notes.pdf');
    expect(tooltip.querySelector('.citation-tooltip-headings')!.textContent).toBe(
      'Chapter 1 › Scope'
    );
    expect(tooltip.querySelector('.citation-tooltip-open')!.getAttribute('href')).toBe(
      '/preview/f-3'
    );
    // Single line breaks from PDF extraction render as one flowing paragraph.
    const paragraphs = tooltip.querySelectorAll<HTMLElement>('.citation-tooltip-text p');
    expect(paragraphs.length).toBe(1);
    expect(paragraphs[0].innerText).toBe('The original passage.');

    marker.dispatchEvent(new MouseEvent('mouseout', { bubbles: true }));
    tick(150);
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('.citation-tooltip')).toBeNull();
  }));

  it('shows the cited chunk on keyboard focus', () => {
    const marker = renderCitedMessage('The original passage.');

    marker.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('.citation-tooltip')).toBeTruthy();
  });

  it('shows nothing for a citation without chunk text', () => {
    const marker = renderCitedMessage(undefined);

    marker.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('.citation-tooltip')).toBeNull();
  });

  it('links citations through the caller-provided preview builder', () => {
    renderCitedMessage('x');
    const link: HTMLAnchorElement = fixture.nativeElement.querySelector('.citation-item');
    expect(link.getAttribute('href')).toBe('/preview/f-3');
  });

  it('renders teacher messages with an author label and no copy button', () => {
    setMessages([
      { id: 'teacher-1', role: 'teacher', content: 'Stay on topic', timestamp: new Date() },
    ]);
    const row: HTMLElement = fixture.nativeElement.querySelector('.message-teacher');
    expect(row).toBeTruthy();
    expect(row.querySelector('.message-author')).toBeTruthy();
    expect(row.querySelector('.message-copy-btn')).toBeNull();
  });

  it('hides the copy button while the answer is still streaming', () => {
    fixture.componentRef.setInput('streamingMessageId', 'assistant-1');
    setMessages([
      { id: 'assistant-1', role: 'assistant', content: 'partial', timestamp: new Date() },
    ]);
    expect(fixture.nativeElement.querySelector('.message-copy-btn')).toBeNull();
    expect(component.renderMermaidFor({ id: 'assistant-1', role: 'assistant', content: '', timestamp: new Date() })).toBeFalse();

    fixture.componentRef.setInput('streamingMessageId', null);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.message-copy-btn')).toBeTruthy();
  });
});
