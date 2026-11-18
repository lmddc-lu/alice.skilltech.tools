import { HttpErrorResponse } from '@angular/common/http';
import { RoomFlagOut, RoomMessageOut, RoomOut } from '../../../interfaces/session-i';
import {
  elapsedFraction,
  endsAtIsValid,
  flagReasonKey,
  mergeRoomFlags,
  mergeRoomMessages,
  sessionWelcomeFrom,
  welcomeDraftFrom,
  welcomeDraftIsValid,
  parseRoomNames,
  roomAccessErrorCode,
  roomUnavailableReason,
  roomDisplayState,
} from './session-format';

const NOW = Date.parse('2026-09-07T14:00:00Z');

function room(overrides: Partial<RoomOut>): RoomOut {
  return {
    id: 'r1',
    position: 1,
    name: 'Groupe 1',
    join_code: 'abc',
    access_code: null,
    status: 'open',
    bound: true,
    bound_at: '2026-09-07T13:50:00Z',
    connected: true,
    message_count: 3,
    last_activity_at: '2026-09-07T13:59:30Z',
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

describe('session-format', () => {
  it('derives the dashboard state of a room', () => {
    const idle = 3 * 60_000;
    expect(roomDisplayState(room({}), NOW, idle)).toBe('active');
    expect(roomDisplayState(room({ last_activity_at: '2026-09-07T13:50:00Z' }), NOW, idle)).toBe('idle');
    expect(roomDisplayState(room({ bound: false, bound_at: null, last_activity_at: null }), NOW, idle)).toBe('waiting');
    expect(roomDisplayState(room({ status: 'paused' }), NOW, idle)).toBe('paused');
    expect(roomDisplayState(room({ status: 'closed' }), NOW, idle)).toBe('closed');
  });

  it('parses pasted room names, trimming and deduplicating', () => {
    expect(parseRoomNames(' Groupe 1 \n\nGroupe 2\ngroupe 1\nLéa & Tom\n')).toEqual([
      'Groupe 1',
      'Groupe 2',
      'Léa & Tom',
    ]);
  });

  it('accepts end times within the window only', () => {
    const now = new Date(NOW);
    expect(endsAtIsValid(new Date(NOW + 60_000), now, 24)).toBeTrue();
    expect(endsAtIsValid(new Date(NOW), now, 24)).toBeFalse();
    expect(endsAtIsValid(new Date(NOW + 25 * 3_600_000), now, 24)).toBeFalse();
  });

  it('measures the elapsed share of a session, clamped to [0, 1]', () => {
    const start = '2026-09-07T13:00:00Z';
    const end = '2026-09-07T15:00:00Z';
    expect(elapsedFraction(start, end, NOW)).toBe(0.5);
    expect(elapsedFraction(start, end, NOW - 2 * 3_600_000)).toBe(0);
    expect(elapsedFraction(start, end, NOW + 2 * 3_600_000)).toBe(1);
  });

  it('turns the welcome form into the API shape and back', () => {
    const draft = welcomeDraftFrom({
      prompt_suggestions: null,
      opening_question_source: 'chatbot',
      opening_question: null,
    });
    expect(draft.suggestionSource).toBe('chatbot');
    // blank rows and languages left with nothing are dropped
    const own = { ...draft, suggestionSource: 'session' as const, suggestions: { fr: [' pH ? ', '  '], de: ['  '] } };
    expect(sessionWelcomeFrom(own).prompt_suggestions).toEqual({ fr: ['pH ?'] });
    const asked = { ...own, openingSource: 'session' as const, openingQuestion: { fr: '  ' } };
    expect(welcomeDraftIsValid(asked)).toBeFalse();
    const answered = { ...asked, openingQuestion: { fr: '  ', en: ' Hello? ' } };
    expect(welcomeDraftIsValid(answered)).toBeTrue();
    expect(sessionWelcomeFrom(answered).opening_question).toEqual({ en: 'Hello?' });
  });

  it('names what a flag removed, or stays general', () => {
    expect(flagReasonKey([{ type: 'EMAIL_ADDRESS', score: 0.9, masked: true }])).toBe(
      'sessions.flag.removed.email'
    );
    expect(
      flagReasonKey([
        { type: 'IBAN_CODE', score: 0.9, masked: true },
        { type: 'BANK_ACCOUNT_NUMBER', score: 0.8, masked: true },
      ])
    ).toBe('sessions.flag.removed.bankAccount');
    expect(
      flagReasonKey([
        { type: 'PERSON', score: 0.9, masked: true },
        { type: 'EMAIL_ADDRESS', score: 0.9, masked: true },
      ])
    ).toBe('sessions.flag.removed.several');
    expect(flagReasonKey([])).toBe('sessions.flag.removed.other');
    // flags stored before the choice was recorded keep the removed wording
    expect(flagReasonKey([{ type: 'PERSON', score: 0.9, masked: null }])).toBe('sessions.flag.removed.name');
  });

  it('says what reached the AI unmasked when the student kept it', () => {
    // kept the name; the IBAN is masked whatever the choice
    expect(
      flagReasonKey([
        { type: 'PERSON', score: 0.9, masked: false },
        { type: 'IBAN_CODE', score: 1, masked: true },
      ])
    ).toBe('sessions.flag.sent.name');
    expect(
      flagReasonKey([
        { type: 'PERSON', score: 0.9, masked: false },
        { type: 'STREET_ADDRESS', score: 0.9, masked: false },
      ])
    ).toBe('sessions.flag.sent.several');
  });

  it('reads the access error code from an HTTP error body', () => {
    expect(roomAccessErrorCode({ error: { detail: { code: 'room_full' } } })).toBe('room_full');
    expect(roomAccessErrorCode({ error: { detail: 'Not found' } })).toBeNull();
    expect(roomAccessErrorCode(null)).toBeNull();
  });

  it('merges a fetched transcript with stream messages, one per id, in seq order', () => {
    const line = (id: string, seq: number): RoomMessageOut => ({
      id,
      seq,
      role: 'student',
      content: id,
      created_at: '2026-11-16T10:00:00Z',
    });
    // The stream delivered m3 while the fetch (m1, m2, m3) was in flight.
    const merged = mergeRoomMessages([line('m3', 3)], [line('m1', 1), line('m2', 2), line('m3', 3)]);
    expect(merged.map((m) => m.id)).toEqual(['m1', 'm2', 'm3']);
  });

  it('merges fetched flags without overwriting the local state of a shown flag', () => {
    const flag = (id: string, dismissed_at: string | null): RoomFlagOut => ({
      id,
      message_id: null,
      message_seq: null,
      category: 'personal_data',
      severity: 'medium',
      detector: 'presidio',
      entities: [],
      created_at: '2026-11-16T10:00:00Z',
      dismissed_at,
    });
    const merged = mergeRoomFlags([flag('f1', '2026-11-16T10:05:00Z')], [flag('f1', null), flag('f2', null)]);
    expect(merged.map((f) => [f.id, f.dismissed_at])).toEqual([
      ['f1', '2026-11-16T10:05:00Z'],
      ['f2', null],
    ]);
  });

  it('maps a room load error to a reason the room page has a sentence for', () => {
    const refusal = (status: number, code: string | null) =>
      new HttpErrorResponse({ status, error: code ? { detail: { code } } : null });
    expect(roomUnavailableReason(refusal(404, 'room_not_found'))).toBe('room_not_found');
    expect(roomUnavailableReason(refusal(409, 'room_closed'))).toBe('room_closed');
    // a school network shares one address: a 429 is not a missing room
    expect(roomUnavailableReason(refusal(429, null))).toBe('rate_limited');
    // a code the page has no sentence for, or no code at all
    expect(roomUnavailableReason(refusal(409, 'room_full'))).toBe('load_failed');
    expect(roomUnavailableReason(refusal(0, null))).toBe('load_failed');
  });
});
