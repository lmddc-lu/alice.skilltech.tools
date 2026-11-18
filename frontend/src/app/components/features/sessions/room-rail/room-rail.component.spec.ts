import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideTranslateService } from '@ngx-translate/core';

import { RoomRailComponent } from './room-rail.component';
import { RoomOut } from '../../../../interfaces/session-i';

const NOW = Date.parse('2026-09-07T14:00:00Z');

function room(id: string, overrides: Partial<RoomOut>): RoomOut {
  return {
    id,
    position: Number(id.slice(1)),
    name: id,
    join_code: id,
    access_code: null,
    status: 'open',
    bound: true,
    bound_at: '2026-09-07T13:50:00Z',
    connected: true,
    message_count: 3,
    last_activity_at: '2026-09-07T13:59:50Z',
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

describe('RoomRailComponent', () => {
  let fixture: ComponentFixture<RoomRailComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [RoomRailComponent],
      providers: [provideTranslateService({ fallbackLang: 'en', lang: 'en' })],
    }).compileComponents();
    fixture = TestBed.createComponent(RoomRailComponent);
    fixture.componentRef.setInput('now', NOW);
    fixture.componentRef.setInput('rooms', [
      room('r1', {}),
      room('r2', { flag_count: 1 }),
      room('r3', { last_activity_at: '2026-09-07T13:40:00Z' }),
      room('r4', { bound: false, bound_at: null, last_activity_at: null }),
      room('r5', { status: 'paused' }),
      room('r6', { status: 'closed' }),
    ]);
  });

  const grouped = () =>
    fixture.componentInstance.groups().map((g) => [g.id, g.items.map((i) => i.room.id)]);

  it('groups rooms by what they need: alerts, follow-up, active, closed', () => {
    expect(grouped()).toEqual([
      ['alerts', ['r2']],
      ['followUp', ['r3', 'r4', 'r5']],
      ['active', ['r1']],
      ['closed', ['r6']],
    ]);
  });

  it('filters by name and drops empty groups', () => {
    fixture.componentInstance.query.set('r5');
    expect(grouped()).toEqual([['followUp', ['r5']]]);
  });

  it('emits null for the overview and the id for a room', () => {
    const picked: (string | null)[] = [];
    fixture.componentInstance.selected.subscribe((id) => picked.push(id));
    fixture.detectChanges();
    const items: NodeListOf<HTMLButtonElement> = fixture.nativeElement.querySelectorAll('.room-rail-item');
    items[0].click();
    items[1].click();
    expect(picked).toEqual([null, 'r2']);
  });

  it('puts the newest alert first', () => {
    const flag = (id: string, at: string) => ({
      id,
      message_id: null,
      message_seq: 1,
      category: 'personal_data' as const,
      severity: 'low' as const,
      detector: 'pii',
      entities: [],
      created_at: at,
      dismissed_at: null,
    });
    fixture.componentRef.setInput('rooms', [
      room('r1', { flag_count: 1, latest_flag: flag('f1', '2026-09-07T13:50:00Z') }),
      room('r2', { flag_count: 1, latest_flag: flag('f2', '2026-09-07T13:58:00Z') }),
    ]);
    expect(grouped()).toEqual([['alerts', ['r2', 'r1']]]);
  });

  it('marks unread rooms', () => {
    fixture.componentRef.setInput('unreadIds', new Set(['r1']));
    fixture.detectChanges();
    const unread: NodeListOf<HTMLElement> = fixture.nativeElement.querySelectorAll('.room-rail-item.is-unread');
    expect(unread.length).toBe(1);
    expect(unread[0].querySelector('.room-rail-unread')).not.toBeNull();
  });

  it('moves with the arrow keys and goes back to the overview with Escape', () => {
    const picked: (string | null)[] = [];
    fixture.componentInstance.selected.subscribe((id) => picked.push(id));
    fixture.detectChanges();
    const key = (k: string) => document.dispatchEvent(new KeyboardEvent('keydown', { key: k }));
    key('ArrowDown');
    fixture.componentRef.setInput('selectedId', 'r2');
    key('ArrowDown');
    key('Escape');
    expect(picked).toEqual(['r2', 'r3', null]);
  });

  it('ignores the keys while typing', () => {
    const picked: (string | null)[] = [];
    fixture.componentInstance.selected.subscribe((id) => picked.push(id));
    fixture.detectChanges();
    const input: HTMLInputElement = fixture.nativeElement.querySelector('input');
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    expect(picked).toEqual([]);
  });
});
