import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';

import { RoomCardComponent } from './room-card.component';
import { RoomOut } from '../../../../interfaces/session-i';

const NOW = Date.parse('2026-09-07T14:00:00Z');

function room(overrides: Partial<RoomOut>): RoomOut {
  return {
    id: 'r1',
    position: 3,
    name: 'Léa & Tom',
    join_code: 'abc',
    access_code: 'ABC234',
    status: 'open',
    bound: true,
    bound_at: '2026-09-07T13:50:00Z',
    connected: true,
    message_count: 14,
    last_activity_at: '2026-09-07T13:59:56Z',
    flag_count: 0,
    max_flag_severity: null,
    closed_at: null,
    summary_status: 'none',
    summary: null,
    summary_error_code: null,
    summary_generated_at: null,
    transcript_deleted_at: null,
    latest_flag: null,
    last_student_message: null,
    ...overrides,
  };
}

function labels(host: HTMLElement, selector: string): string[] {
  const items: NodeListOf<HTMLElement> = host.querySelectorAll(selector);
  return Array.from(items).map((item) => item.textContent!.trim());
}

const MENU_ITEMS = '.room-card-menu-list [ngMenuItem]';

describe('RoomCardComponent', () => {
  let fixture: ComponentFixture<RoomCardComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [RoomCardComponent],
      providers: [provideRouter([]), provideTranslateService({ fallbackLang: 'en', lang: 'en' })],
    }).compileComponents();
    fixture = TestBed.createComponent(RoomCardComponent);
    fixture.componentRef.setInput('sessionId', 's1');
    fixture.componentRef.setInput('now', NOW);
    fixture.componentRef.setInput('showLastMessage', false);
  });

  it('marks a flagged room with a labelled icon, not colour alone', () => {
    fixture.componentRef.setInput('room', room({ flag_count: 2, max_flag_severity: 'medium' }));
    fixture.detectChanges();
    const card: HTMLElement = fixture.nativeElement.querySelector('.room-card');
    const flag: HTMLElement = fixture.nativeElement.querySelector('.room-card-flag');

    expect(card.classList).toContain('flagged');
    expect(flag.getAttribute('aria-label')).toBe('sessions.room.flagged');
  });

  it('says how long ago an active room wrote, and opens the room', () => {
    fixture.componentRef.setInput('room', room({}));
    fixture.detectChanges();
    const host: HTMLElement = fixture.nativeElement;
    const state = host.querySelector('.room-state')!;
    expect(state.getAttribute('data-state')).toBe('active');
    expect(state.textContent).toContain('sessions.room.seconds');
    expect(host.querySelector('.room-card-link')!.getAttribute('href')).toBe('/sessions/s1?room=r1');
  });

  it('keeps pause, device reset and close in the menu', () => {
    fixture.componentRef.setInput('room', room({}));
    fixture.detectChanges();
    const host: HTMLElement = fixture.nativeElement;
    expect(labels(host, MENU_ITEMS)).toEqual([]);

    host.querySelector<HTMLButtonElement>('.room-card-menu-trigger')!.click();
    fixture.detectChanges();
    expect(labels(host, MENU_ITEMS)).toEqual([
      'sessions.room.pause',
      'sessions.room.resetDevice',
      'sessions.room.close',
    ]);
  });

  it('shows the room code while nobody joined, and no device reset', () => {
    fixture.componentRef.setInput('room', room({ bound: false, bound_at: null, last_activity_at: null }));
    fixture.detectChanges();
    const host: HTMLElement = fixture.nativeElement;
    const state = host.querySelector('.room-state')!;
    expect(state.getAttribute('data-state')).toBe('waiting');
    expect(state.textContent).toContain('ABC234');

    host.querySelector<HTMLButtonElement>('.room-card-menu-trigger')!.click();
    fixture.detectChanges();
    expect(labels(host, MENU_ITEMS)).toEqual(['sessions.room.pause', 'sessions.room.close']);
  });

  it('shows the last student message only when asked', () => {
    const last = { id: 'm1', seq: 3, role: 'student' as const, content: 'Et le pH ?', created_at: '2026-09-07T13:59:56Z' };
    fixture.componentRef.setInput('room', room({ last_student_message: last }));
    fixture.detectChanges();
    const host: HTMLElement = fixture.nativeElement;
    expect(host.querySelector('.room-card-preview')).toBeNull();

    fixture.componentRef.setInput('showLastMessage', true);
    fixture.detectChanges();
    expect(host.querySelector('.room-card-preview')!.textContent).toBe('Et le pH ?');
  });

  it('closes the room only once the teacher confirms', () => {
    fixture.componentRef.setInput('room', room({}));
    fixture.detectChanges();
    const host: HTMLElement = fixture.nativeElement;
    const closed: string[] = [];
    fixture.componentInstance.closeRoom.subscribe((id) => closed.push(id));

    host.querySelector<HTMLButtonElement>('.room-card-menu-trigger')!.click();
    fixture.detectChanges();
    host.querySelector<HTMLElement>('.room-card-menu-list .danger')!.click();
    fixture.detectChanges();
    expect(closed).toEqual([]);
    expect(host.querySelector('.room-card-menu-list')!.getAttribute('data-visible')).toBe('false');

    host.querySelector<HTMLButtonElement>('.room-card-confirm .btn-error')!.click();
    fixture.detectChanges();
    expect(closed).toEqual(['r1']);
    expect(host.querySelector('.room-card-confirm')).toBeNull();
  });
});
