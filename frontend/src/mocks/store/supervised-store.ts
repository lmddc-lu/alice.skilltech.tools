import {
  EntityScore,
  FlagSeverity,
  RoomFlagOut,
  RoomMessageOut,
  RoomMessageRole,
  RoomOut,
  RoomSummary,
  SessionRoomStatus,
  SupervisedSessionDetail,
  SupervisedSessionStatus,
} from '../../app/interfaces/session-i';
import {
  mockClosingSession,
  mockEndedSession,
  mockFlagsFor,
  mockLiveSession,
  mockOpenSession,
  mockTranscriptFor,
} from '../fixtures/sessions.fixture';

// Supervised-session state of the mock backend. It lives in localStorage so
// every tab of the browser shares it: a teacher dashboard and a student room
// open side by side see the same rooms, like two clients of the real API.
// Handlers read it fresh on each request and write it back in the same tick.

export interface SupervisedMockState {
  sessions: SupervisedSessionDetail[];
  messages: Record<string, RoomMessageOut[]>;
  flags: Record<string, RoomFlagOut[]>;
  // join codes this browser holds; stands in for the HttpOnly room cookie,
  // which the service worker cannot set
  joined: string[];
}

export const SUPERVISED_STORAGE_KEY = 'mockSupervised:state';

const SEVERITY_RANK: Record<FlagSeverity, number> = { low: 0, medium: 1, high: 2 };
const HIGH_SEVERITY_TYPES = new Set(['IBAN_CODE', 'CREDIT_CARD']);
const LOW_SEVERITY_TYPES = new Set(['PERSON']);

function seedState(): SupervisedMockState {
  const fixtures = [mockLiveSession, mockOpenSession, mockClosingSession, mockEndedSession];
  const rooms = fixtures.flatMap((s) => s.rooms);
  const messages = Object.fromEntries(rooms.map((r) => [r.id, mockTranscriptFor(r)]));
  const sessions = fixtures.map((s) => ({
    ...structuredClone(s),
    rooms: s.rooms.map((r) => ({
      ...structuredClone(r),
      last_student_message:
        r.last_student_message ?? messages[r.id].filter((m) => m.role === 'student').at(-1) ?? null,
    })),
  }));
  const flags = Object.fromEntries(rooms.map((r) => [r.id, mockFlagsFor(r.id)]));
  return { sessions, messages, flags, joined: [] };
}

export function readSupervisedState(): SupervisedMockState {
  const raw = localStorage.getItem(SUPERVISED_STORAGE_KEY);
  if (raw !== null) return JSON.parse(raw) as SupervisedMockState;
  const seeded = seedState();
  localStorage.setItem(SUPERVISED_STORAGE_KEY, JSON.stringify(seeded));
  return seeded;
}

// Read, change and write back the shared state; returns what `change` returns.
export function updateSupervisedState<T>(change: (state: SupervisedMockState) => T): T {
  const state = readSupervisedState();
  const result = change(state);
  localStorage.setItem(SUPERVISED_STORAGE_KEY, JSON.stringify(state));
  return result;
}

export function resetSupervisedState(): void {
  localStorage.removeItem(SUPERVISED_STORAGE_KEY);
}

// Like the API, a session is over once its end time passed, even before the
// sweep marked it ended.
export function effectiveSessionStatus(session: SupervisedSessionDetail, now: Date): SupervisedSessionStatus {
  return session.status === 'ended' || new Date(session.ends_at) <= now ? 'ended' : 'active';
}

export function findSessionRoom(
  state: SupervisedMockState,
  sessionId: string,
  roomId: string
): { session: SupervisedSessionDetail; room: RoomOut } | null {
  const session = state.sessions.find((s) => s.id === sessionId);
  const room = session?.rooms.find((r) => r.id === roomId);
  return session && room ? { session, room } : null;
}

export function findRoomByJoinCode(
  state: SupervisedMockState,
  joinCode: string
): { session: SupervisedSessionDetail; room: RoomOut } | null {
  for (const session of state.sessions) {
    const room = session.rooms.find((r) => r.join_code === joinCode);
    if (room) return { session, room };
  }
  return null;
}

export function findRoomById(
  state: SupervisedMockState,
  roomId: string
): { session: SupervisedSessionDetail; room: RoomOut } | null {
  for (const session of state.sessions) {
    const room = session.rooms.find((r) => r.id === roomId);
    if (room) return { session, room };
  }
  return null;
}

export function roomMessages(state: SupervisedMockState, roomId: string): RoomMessageOut[] {
  return state.messages[roomId] ?? [];
}

// Sequence numbers continue from the room's counter, which fixtures set even
// for rooms whose transcript is shorter.
export function appendMessage(
  state: SupervisedMockState,
  room: RoomOut,
  role: RoomMessageRole,
  content: string,
  now: Date
): RoomMessageOut {
  const message: RoomMessageOut = {
    id: `m-${crypto.randomUUID()}`,
    seq: room.message_count + 1,
    role,
    content,
    created_at: now.toISOString(),
  };
  state.messages[room.id] = [...roomMessages(state, room.id), message];
  room.message_count = message.seq;
  room.last_activity_at = message.created_at;
  if (role === 'student') room.last_student_message = message;
  return message;
}

function severityFor(entities: EntityScore[]): FlagSeverity {
  const types = entities.map((e) => e.type);
  if (types.some((t) => HIGH_SEVERITY_TYPES.has(t))) return 'high';
  if (types.every((t) => LOW_SEVERITY_TYPES.has(t))) return 'low';
  return 'medium';
}

function refreshFlagCounters(state: SupervisedMockState, room: RoomOut): void {
  const active = (state.flags[room.id] ?? []).filter((f) => f.dismissed_at === null);
  room.flag_count = active.length;
  room.max_flag_severity = active.reduce<FlagSeverity | null>(
    (max, f) => (max === null || SEVERITY_RANK[f.severity] > SEVERITY_RANK[max] ? f.severity : max),
    null
  );
  room.latest_flag = active.at(-1) ?? null;
}

export function addFlag(
  state: SupervisedMockState,
  room: RoomOut,
  message: RoomMessageOut,
  entities: EntityScore[],
  now: Date
): RoomFlagOut {
  const flag: RoomFlagOut = {
    id: `flag-${crypto.randomUUID()}`,
    message_id: message.id,
    message_seq: message.seq,
    category: 'personal_data',
    severity: severityFor(entities),
    detector: 'pii-filter',
    entities,
    created_at: now.toISOString(),
    dismissed_at: null,
  };
  state.flags[room.id] = [...(state.flags[room.id] ?? []), flag];
  refreshFlagCounters(state, room);
  return flag;
}

export function dismissFlag(state: SupervisedMockState, room: RoomOut, flagId: string, now: Date): boolean {
  const flag = (state.flags[room.id] ?? []).find((f) => f.id === flagId);
  if (!flag || flag.dismissed_at !== null) return false;
  flag.dismissed_at = now.toISOString();
  refreshFlagCounters(state, room);
  return true;
}

// The summary lands and the transcript is deleted, as the API's sweep does.
export function storeSummary(state: SupervisedMockState, room: RoomOut, summary: RoomSummary | null, now: Date): void {
  room.summary_status = 'done';
  room.summary = summary;
  room.summary_error_code = null;
  room.summary_generated_at = now.toISOString();
  room.transcript_deleted_at = now.toISOString();
  room.last_student_message = null;
  state.messages[room.id] = [];
}

// Closing is terminal: a room without any message is done at once, the
// others wait for the summary sweep.
export function setRoomStatus(
  state: SupervisedMockState,
  room: RoomOut,
  status: SessionRoomStatus,
  now: Date
): void {
  room.status = status;
  if (status !== 'closed') return;
  room.closed_at = now.toISOString();
  if (roomMessages(state, room.id).length === 0) {
    storeSummary(state, room, null, now);
  } else {
    room.summary_status = 'pending';
  }
}

// Ends the session and closes its rooms; returns the rooms that changed.
export function endSession(state: SupervisedMockState, session: SupervisedSessionDetail, now: Date): RoomOut[] {
  session.status = 'ended';
  session.ended_at = now.toISOString();
  const changed = session.rooms.filter((r) => r.status !== 'closed');
  changed.forEach((r) => setRoomStatus(state, r, 'closed', now));
  return changed;
}
