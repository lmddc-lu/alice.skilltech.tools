// Supervised sessions: teacher-supervised classroom runs of a chatbot.
// Mirrors api/app/api_v2/routes/supervised/schemas.py; every status and code
// is a wire value translated by the UI, every datetime an ISO string in UTC.

import { InterfaceLanguage, LocalizedSuggestions, LocalizedText } from '../core/interface-language';
import { ChatbotBranding, ChatbotPersonaType } from './chatbot-i';

export type SessionIdentificationMode = 'named' | 'open';
export type SupervisedSessionStatus = 'active' | 'ended';
export type SessionRoomStatus = 'open' | 'paused' | 'closed';
export type RoomMessageRole = 'student' | 'assistant' | 'teacher';
export type FlagCategory = 'personal_data';
export type FlagSeverity = 'low' | 'medium' | 'high';
export type RoomSummaryStatus = 'none' | 'pending' | 'done' | 'failed';
export type OpeningQuestionSource = 'chatbot' | 'session' | 'none';
export type RoomSummaryErrorCode =
  | 'llm_unavailable'
  | 'llm_timeout'
  | 'llm_empty'
  | 'attempts_exhausted';
export type RoomAccessErrorCode =
  | 'room_not_found'
  | 'session_ended'
  | 'room_closed'
  | 'room_paused'
  | 'room_full'
  | 'session_full'
  | 'pseudonym_required'
  | 'room_access_revoked'
  | 'pii_filter_unavailable'
  | 'transcript_deleted'
  | 'chatbot_unavailable';

// Shape of a refused student request: `{"detail": {"code": ...}}`.
export interface RoomAccessErrorBody {
  detail: { code: RoomAccessErrorCode };
}

export interface EntityScore {
  type: string;
  score: number;
  // false: reached the AI as typed (the student chose to keep it); null on
  // flags stored before this was recorded
  masked: boolean | null;
}

export interface RoomMessageOut {
  id: string;
  seq: number;
  role: RoomMessageRole;
  content: string;
  created_at: string;
}

export interface RoomFlagOut {
  id: string;
  message_id: string | null;
  message_seq: number | null;
  category: FlagCategory;
  severity: FlagSeverity;
  detector: string;
  entities: EntityScore[];
  created_at: string;
  dismissed_at: string | null;
}

export interface RoomOut {
  id: string;
  position: number;
  name: string | null;
  join_code: string;
  // the code that leads to this room in named mode; null in open mode
  access_code: string | null;
  status: SessionRoomStatus;
  bound: boolean;
  bound_at: string | null;
  connected: boolean;
  message_count: number;
  last_activity_at: string | null;
  flag_count: number;
  max_flag_severity: FlagSeverity | null;
  closed_at: string | null;
  summary_status: RoomSummaryStatus;
  summary: RoomSummary | null;
  summary_error_code: RoomSummaryErrorCode | null;
  summary_generated_at: string | null;
  transcript_deleted_at: string | null;
  // the newest undismissed flag, for the "to check" list
  latest_flag: RoomFlagOut | null;
  // the student's newest message; null once the transcript is purged
  last_student_message: RoomMessageOut | null;
}

// A closed room's AI summary: lists of plain-text points in the session
// language, empty when there is nothing to report.
export interface RoomSummary {
  questions: string[];
  topics: string[];
  difficulties: string[];
  flagged: string[];
  follow_up: string[];
}

export interface SupervisedSessionSummary {
  id: string;
  chatbot_id: string | null;
  chatbot_name: string;
  // the chatbot's look; both null once it is deleted (the avatar also when
  // the chatbot has no custom one)
  chatbot_avatar_url: string | null;
  chatbot_persona_type: ChatbotPersonaType | null;
  title: string;
  identification_mode: SessionIdentificationMode;
  language: InterfaceLanguage;
  status: SupervisedSessionStatus;
  created_at: string;
  ends_at: string;
  ended_at: string | null;
  room_count: number;
  bound_room_count: number;
  flagged_room_count: number;
}

export interface SupervisedSessionDetail extends SupervisedSessionSummary {
  // the join page students open, where they type an access code
  join_url: string;
  // the code students type with their pseudonym in open mode; null in named
  // mode, where every room carries its own
  access_code: string | null;
  welcome: SessionWelcome;
  rooms: RoomOut[];
}

// What students see on entering a room, per interface language.
// `prompt_suggestions` null means the chatbot's own; `opening_question` is
// set, with at least one language, exactly when the source is 'session'.
export interface SessionWelcome {
  prompt_suggestions: LocalizedSuggestions | null;
  opening_question_source: OpeningQuestionSource;
  opening_question: LocalizedText | null;
}

export interface RoomsSpecIn {
  count: number | null;
  names: string[] | null;
}

export interface SupervisedSessionCreate {
  chatbot_id: string;
  title: string;
  identification_mode: SessionIdentificationMode;
  language: InterfaceLanguage;
  ends_at: string;
  rooms: RoomsSpecIn;
  welcome: SessionWelcome;
}

export interface TeacherMessageCreate {
  content: string;
}

// --- student -----------------------------------------------------------------

export interface RoomPublicInfo {
  join_code: string;
  session_title: string;
  chatbot_name: string;
  // null when the chatbot was deleted since the session was created
  branding: ChatbotBranding | null;
  // the session's starter questions per interface language, or the
  // chatbot's when the session has none of its own; a missing language has none
  prompt_suggestions: LocalizedSuggestions;
  room_name: string | null;
  identification_mode: SessionIdentificationMode;
  status: SessionRoomStatus;
  session_status: SupervisedSessionStatus;
  ends_at: string;
  bound_here: boolean;
}

// What the join page shows once a code is typed, before entering.
export interface RoomEntryInfo {
  session_title: string;
  chatbot_name: string;
  // null when the chatbot was deleted since the session was created
  branding: ChatbotBranding | null;
  identification_mode: SessionIdentificationMode;
  // the room's preset name in named mode; null in open mode
  room_name: string | null;
  ends_at: string;
  requires_pseudonym: boolean;
  // the room this browser already holds for this code, to go straight in
  held_join_code: string | null;
}

export interface RoomEntryRequest {
  access_code: string;
  pseudonym: string | null;
  // picks the opening question a fresh room starts with
  language: InterfaceLanguage;
}

// --- SSE payloads ------------------------------------------------------------

export interface SessionSnapshotEvent {
  session: SupervisedSessionDetail;
}

export interface SessionStatusEvent {
  status: SupervisedSessionStatus;
  ended_at: string | null;
}

export interface RoomMessageEvent {
  room_id: string;
  message: RoomMessageOut;
}

export interface RoomFlagEvent {
  room_id: string;
  flag: RoomFlagOut;
}

export interface RoomSnapshotEvent {
  room: RoomPublicInfo;
  messages: RoomMessageOut[];
}

export interface RoomStatusEvent {
  status: SessionRoomStatus;
  session_status: SupervisedSessionStatus;
  ends_at: string;
  // sent again so a change made on the dashboard reaches open pages
  prompt_suggestions: LocalizedSuggestions;
}

export interface StudentFlagNotice {
  category: FlagCategory;
  message_seq: number;
}

export type SessionEvent =
  | { type: 'snapshot'; data: SessionSnapshotEvent }
  | { type: 'session'; data: SessionStatusEvent }
  | { type: 'room'; data: RoomOut }
  | { type: 'message'; data: RoomMessageEvent }
  | { type: 'flag'; data: RoomFlagEvent };

export type RoomEvent =
  | { type: 'snapshot'; data: RoomSnapshotEvent }
  | { type: 'message'; data: RoomMessageEvent }
  | { type: 'room'; data: RoomStatusEvent }
  | { type: 'flag'; data: StudentFlagNotice }
  | { type: 'access_revoked' };

export const SESSION_EVENT_NAMES = ['snapshot', 'session', 'room', 'message', 'flag'] as const;
export const ROOM_EVENT_NAMES = ['snapshot', 'message', 'room', 'flag', 'access_revoked'] as const;
