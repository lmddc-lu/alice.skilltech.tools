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
    fixture.componentRef.setInput('openingQuestion', null);
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('renders messages through the shared message list with the chatbot preview links', () => {
    component.messages.set([
      {
        id: 'assistant-1',
        role: 'assistant',
        content: 'claim [3]',
        timestamp: new Date(),
        citations: [{ id: 3, file_name: 'notes.pdf', file_id: 'f-3', score: 0.9 }],
      },
    ]);
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('.message-assistant')).toBeTruthy();
    const link: HTMLAnchorElement = fixture.nativeElement.querySelector('.citation-item');
    expect(link.getAttribute('href')).toContain('/chatbots/test-bot/files/f-3/preview');
  });

  it('opens with the opening question and sends it as the first turn', () => {
    fixture.componentRef.setInput('openingQuestion', 'What did you learn yesterday?');
    fixture.componentRef.setInput('promptSuggestions', ['Summarize the lesson']);
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('.message-assistant')).toBeTruthy();
    expect(component.displayMessages()[0].content).toBe('What did you learn yesterday?');
    expect(fixture.nativeElement.querySelector('.suggestion-chip')).toBeTruthy();

    // the request stays pending: only its body matters here
    const fetchSpy = spyOn(window, 'fetch').and.returnValue(new Promise<Response>(() => undefined));
    component.userInput.set('The French Revolution');
    component.sendMessage();

    const body = JSON.parse(fetchSpy.calls.mostRecent().args[1]!.body as string);
    expect(body.messages).toEqual([
      { role: 'assistant', content: 'What did you learn yesterday?', pii_choice: null },
      { role: 'user', content: 'The French Revolution', pii_choice: null },
    ]);
  });

  it('marks the last assistant message as streaming while an answer is loading', () => {
    component.messages.set([
      { id: 'user-1', role: 'user', content: 'q', timestamp: new Date() },
      { id: 'assistant-1', role: 'assistant', content: 'partial', timestamp: new Date() },
    ]);
    component.isLoading.set(true);
    expect(component.streamingMessageId()).toBe('assistant-1');
    component.isLoading.set(false);
    expect(component.streamingMessageId()).toBeNull();
  });
});
