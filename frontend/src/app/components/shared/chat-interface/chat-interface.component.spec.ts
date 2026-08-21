import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideTranslateService } from '@ngx-translate/core';
import { provideMarkdown } from 'ngx-markdown';

import { ChatInterfaceComponent } from './chat-interface.component';

describe('ChatInterfaceComponent', () => {
  let component: ChatInterfaceComponent;
  let fixture: ComponentFixture<ChatInterfaceComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatInterfaceComponent],
      providers: [
        provideHttpClient(),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
        provideMarkdown(),
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(ChatInterfaceComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('chatbotId', 'test-bot');
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  // Stands in for the SVG mermaid renders inside the markdown output.
  function renderDiagram(): SVGElement {
    component.messages.set([
      {
        id: 'assistant-1',
        role: 'assistant' as const,
        content: 'diagram',
        timestamp: new Date(),
      },
    ]);
    fixture.detectChanges();
    const markdown: HTMLElement =
      fixture.nativeElement.querySelector('markdown');
    markdown.innerHTML = '<div class="mermaid"><svg id="diagram-1"></svg></div>';
    return markdown.querySelector('svg')!;
  }

  it('zooms a diagram on click and restores it on the next click', () => {
    const svg = renderDiagram();

    svg.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    fixture.detectChanges();

    const overlay: HTMLElement =
      fixture.nativeElement.querySelector('.diagram-zoom');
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
    const markdown: HTMLElement =
      fixture.nativeElement.querySelector('markdown');

    markdown.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('.diagram-zoom')).toBeNull();
  });
});
