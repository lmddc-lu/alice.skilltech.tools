import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { CdkDragDrop } from '@angular/cdk/drag-drop';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';

import { ChatbotListComponent } from './chatbot-list.component';
import { ChatbotI, ChatbotStatus } from '../../../../interfaces/chatbot-i';

function chatbot(id: string): ChatbotI {
  return {
    id,
    name: id,
    description: null,
    updated_at: '2026-11-18T10:00:00Z',
    status: ChatbotStatus.READY,
    persona_type: 'assistant',
    avatar_url: null,
    file_count: 1,
    course_count: 0,
    url_count: 0,
  };
}

// only the indexes are read by the component
function drop(previousIndex: number, currentIndex: number): CdkDragDrop<ChatbotI[]> {
  return { previousIndex, currentIndex } as CdkDragDrop<ChatbotI[]>;
}

describe('ChatbotListComponent', () => {
  let component: ChatbotListComponent;
  let fixture: ComponentFixture<ChatbotListComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatbotListComponent],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
      ],
    })
    .compileComponents();

    fixture = TestBed.createComponent(ChatbotListComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  describe('drag to reorder', () => {
    let http: HttpTestingController;
    let ids: string[];

    beforeEach(() => {
      http = TestBed.inject(HttpTestingController);
      // one full page and two cards on the second
      ids = Array.from({ length: component.pageSize() + 2 }, (_, i) => `cb-${i}`);
      http
        .expectOne((req) => req.method === 'GET' && req.url.endsWith('/chatbots'))
        .flush(ids.map(chatbot));
    });

    it('moves the card within the whole list and saves that order', () => {
      component.currentPage.set(2);
      // the second card of page 2 dropped on the first
      component.onDrop(drop(1, 0));

      const last = ids.length - 1;
      const expected = [...ids.slice(0, last - 1), ids[last], ids[last - 1]];
      const save = http.expectOne((req) => req.method === 'PUT');
      expect(save.request.url).toMatch(/\/chatbots\/order$/);
      expect(save.request.body).toEqual({ chatbot_ids: expected });
      expect(component.chatbots().map((cb) => cb.id)).toEqual(expected);
      save.flush(null, { status: 204, statusText: 'No Content' });

      expect(component.reorderFailed()).toBeFalse();
    });

    it('moves a card dropped on the previous page zone to the end of that page', () => {
      const pageSize = component.pageSize();
      component.currentPage.set(2);
      // the second card of page 2
      component.onDropOnPreviousPage(drop(1, 0));

      const expected = [
        ...ids.slice(0, pageSize - 1),
        ids[pageSize + 1],
        ids[pageSize - 1],
        ids[pageSize],
      ];
      const save = http.expectOne((req) => req.method === 'PUT');
      expect(save.request.body).toEqual({ chatbot_ids: expected });
      expect(component.currentPage()).toBe(1);
    });

    it('moves a card dropped on the next page zone to the start of that page', () => {
      const pageSize = component.pageSize();
      // the first card of page 1
      component.onDropOnNextPage(drop(0, 0));

      const expected = [...ids.slice(1, pageSize + 1), ids[0], ids[pageSize + 1]];
      const save = http.expectOne((req) => req.method === 'PUT');
      expect(save.request.body).toEqual({ chatbot_ids: expected });
      expect(component.currentPage()).toBe(2);
    });

    // the cards are not rendered: their date pipe needs the real translations
    it('reloads the saved order and says so when saving fails', () => {
      spyOn(console, 'error');
      component.onDrop(drop(0, 1));

      http
        .expectOne((req) => req.method === 'PUT')
        .flush({ detail: 'stale' }, { status: 409, statusText: 'Conflict' });
      http
        .expectOne((req) => req.method === 'GET' && req.url.endsWith('/chatbots'))
        .flush(ids.map(chatbot));

      expect(component.chatbots().map((cb) => cb.id)).toEqual(ids);
      expect(component.reorderFailed()).toBeTrue();
    });
  });
});
