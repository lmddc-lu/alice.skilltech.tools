// Pure helpers shared by the supervised-session views.

import { HttpErrorResponse } from '@angular/common/http';
import {
  EntityScore,
  OpeningQuestionSource,
  RoomAccessErrorCode,
  RoomFlagOut,
  RoomMessageOut,
  RoomOut,
  SessionWelcome,
} from '../../../interfaces/session-i';
import {
  LocalizedSuggestions,
  LocalizedText,
  compactSuggestions,
  compactText,
} from '../../../core/interface-language';

// What the dashboard shows for a room: the stored status, refined for open
// rooms into waiting (nobody joined), active, or idle (no recent activity).
export type RoomDisplayState = 'waiting' | 'active' | 'idle' | 'paused' | 'closed';

export function roomDisplayState(
  room: RoomOut,
  now: number,
  idleAfterMs: number
): RoomDisplayState {
  if (room.status === 'closed') return 'closed';
  if (room.status === 'paused') return 'paused';
  if (!room.bound) return 'waiting';
  const lastIso = room.last_activity_at ?? room.bound_at;
  const last = lastIso ? Date.parse(lastIso) : 0;
  return now - last > idleAfterMs ? 'idle' : 'active';
}

export function secondsSince(iso: string | null, now: number): number | null {
  if (!iso) return null;
  return Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
}

// A short elapsed time for the room tiles: seconds under a minute, then
// minutes ("22 s", "3 min"), as a translation key and its count.
export function shortDuration(seconds: number): { key: string; count: number } {
  return seconds < 60
    ? { key: 'sessions.room.seconds', count: seconds }
    : { key: 'sessions.room.minutes', count: Math.floor(seconds / 60) };
}

export function minutesUntil(iso: string, now: number): number {
  return Math.max(0, Math.ceil((Date.parse(iso) - now) / 60_000));
}

// Share of the span from `startIso` to `endIso` already elapsed at `now`,
// clamped to [0, 1].
export function elapsedFraction(startIso: string, endIso: string, now: number): number {
  const start = Date.parse(startIso);
  const span = Date.parse(endIso) - start;
  if (span <= 0) return 1;
  return Math.min(1, Math.max(0, (now - start) / span));
}

// Whether the instant falls on the same local calendar day as `now`, so a
// time alone is enough to name it.
export function isSameLocalDay(iso: string, now: Date): boolean {
  return new Date(iso).toDateString() === now.toDateString();
}

// One name per line; blank lines dropped, surrounding spaces trimmed, later
// duplicates (case-insensitive) removed so the API's uniqueness rule holds.
export function parseRoomNames(text: string): string[] {
  const seen = new Set<string>();
  const names: string[] = [];
  for (const raw of text.split('\n')) {
    const name = raw.trim();
    if (!name) continue;
    const key = name.toLocaleLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    names.push(name);
  }
  return names;
}

// The end time must be in the future and within the configured maximum.
export function endsAtIsValid(endsAt: Date, now: Date, maxHours: number): boolean {
  const ms = endsAt.getTime() - now.getTime();
  return ms > 0 && ms <= maxHours * 3_600_000;
}

// Value for an <input type="datetime-local">: local wall-clock, minute precision.
export function toDatetimeLocal(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
    `T${pad(date.getHours())}:${pad(date.getMinutes())}`
  );
}

// The translatable code carried by a refused student request, if any.
export function roomAccessErrorCode(error: unknown): RoomAccessErrorCode | null {
  if (typeof error !== 'object' || error === null) return null;
  const body = (error as { error?: { detail?: { code?: unknown } } }).error;
  const code = body?.detail?.code;
  return typeof code === 'string' ? (code as RoomAccessErrorCode) : null;
}

// A refusal from the API rate limiter. A whole class behind one school
// network shares one address, so this is not the student's fault.
export function isRateLimited(error: unknown): boolean {
  return error instanceof HttpErrorResponse && error.status === 429;
}

// Why the student room page cannot open: the codes it has a sentence for
// (room.unavailable.*), a rate limit, or any other failure.
export type RoomUnavailableReason = 'room_not_found' | 'session_ended' | 'room_closed' | 'rate_limited' | 'load_failed';

export function roomUnavailableReason(error: unknown): RoomUnavailableReason {
  const code = roomAccessErrorCode(error);
  if (code === 'room_not_found' || code === 'session_ended' || code === 'room_closed') return code;
  return isRateLimited(error) ? 'rate_limited' : 'load_failed';
}

// The QR target for an access code: the join page with the code filled in.
export function entryUrl(joinUrl: string, accessCode: string): string {
  return `${joinUrl}/${encodeURIComponent(accessCode)}`;
}

// The welcome form while it is edited, per interface language. The source
// covers every language: a session follows the chatbot's texts in all of
// them, or has its own in all of them. Blank suggestion rows and blank
// languages are dropped on save.
export interface WelcomeDraft {
  suggestionSource: 'chatbot' | 'session';
  suggestions: LocalizedSuggestions;
  openingSource: OpeningQuestionSource;
  openingQuestion: LocalizedText;
}

// New sessions start with the chatbot's own suggestions and question.
export const CHATBOT_WELCOME: SessionWelcome = {
  prompt_suggestions: null,
  opening_question_source: 'chatbot',
  opening_question: null,
};

export function welcomeDraftFrom(welcome: SessionWelcome): WelcomeDraft {
  return {
    suggestionSource: welcome.prompt_suggestions === null ? 'chatbot' : 'session',
    suggestions: welcome.prompt_suggestions ?? {},
    openingSource: welcome.opening_question_source,
    openingQuestion: welcome.opening_question ?? {},
  };
}

export function sessionWelcomeFrom(draft: WelcomeDraft): SessionWelcome {
  return {
    prompt_suggestions: draft.suggestionSource === 'chatbot' ? null : compactSuggestions(draft.suggestions),
    opening_question_source: draft.openingSource,
    opening_question: draft.openingSource === 'session' ? compactText(draft.openingQuestion) : null,
  };
}

// A question of its own must be written in at least one language; every
// other choice is complete.
export function welcomeDraftIsValid(draft: WelcomeDraft): boolean {
  return draft.openingSource !== 'session' || Object.keys(compactText(draft.openingQuestion)).length > 0;
}

// The opening question students will see, per language: the chatbot's, the
// session's own, or none.
export function shownOpeningQuestion(draft: WelcomeDraft, chatbotQuestion: LocalizedText): LocalizedText {
  switch (draft.openingSource) {
    case 'chatbot':
      return chatbotQuestion;
    case 'session':
      return draft.openingQuestion;
    case 'none':
      return {};
  }
}

// The suggestions students will see, per language.
export function shownSuggestions(draft: WelcomeDraft, chatbotSuggestions: LocalizedSuggestions): LocalizedSuggestions {
  return draft.suggestionSource === 'chatbot' ? chatbotSuggestions : draft.suggestions;
}

// PII filter labels grouped by what the teacher is told was removed.
const FLAG_REASON_BY_TYPE: Record<string, string> = {
  PERSON: 'name',
  EMAIL_ADDRESS: 'email',
  PHONE_NUMBER: 'phone',
  STREET_ADDRESS: 'address',
  DATE_OF_BIRTH: 'birthDate',
  IP_ADDRESS: 'ipAddress',
  IBAN_CODE: 'bankAccount',
  BANK_ACCOUNT_NUMBER: 'bankAccount',
  CREDIT_CARD: 'card',
  PASSPORT_NUMBER: 'idNumber',
  ID_CARD_NUMBER: 'idNumber',
  SOCIAL_SECURITY_NUMBER: 'idNumber',
  LU_NATIONAL_ID: 'idNumber',
  TAX_ID: 'idNumber',
};

// Translation key of the sentence saying what happened to the personal data
// of a flagged message: what reached the AI unmasked when anything did,
// otherwise what was removed. One kind names it, several or unknown ones stay
// general.
export function flagReasonKey(entities: EntityScore[]): string {
  const sent = entities.filter((e) => e.masked === false);
  const [outcome, described] = sent.length > 0 ? ['sent', sent] : ['removed', entities];
  const reasons = new Set(described.map((e) => FLAG_REASON_BY_TYPE[e.type.toUpperCase()] ?? 'other'));
  if (reasons.size > 1) return `sessions.flag.${outcome}.several`;
  const [only] = reasons;
  return `sessions.flag.${outcome}.${only ?? 'other'}`;
}

// Stored room messages from a fetched transcript and from the event stream,
// one entry per id, in conversation order. A transcript fetch can answer
// after stream events that arrived meanwhile, so it is merged, never set.
export function mergeRoomMessages(current: RoomMessageOut[], incoming: RoomMessageOut[]): RoomMessageOut[] {
  const known = new Set(current.map((m) => m.id));
  return [...current, ...incoming.filter((m) => !known.has(m.id))].sort((a, b) => a.seq - b.seq);
}

// Room flags from a fetch and from the event stream, one entry per id. A
// flag already shown keeps its local state (e.g. dismissed meanwhile).
export function mergeRoomFlags(current: RoomFlagOut[], incoming: RoomFlagOut[]): RoomFlagOut[] {
  const known = new Set(current.map((f) => f.id));
  return [...current, ...incoming.filter((f) => !known.has(f.id))];
}
