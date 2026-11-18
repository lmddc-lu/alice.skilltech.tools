import { http, HttpResponse } from 'msw';
import { environment } from '../../environments/environment';
import {
  RoomMessageOut,
  RoomOut,
  SessionRoomStatus,
  SessionWelcome,
  SupervisedSessionCreate,
  SupervisedSessionDetail,
  SupervisedSessionSummary,
} from '../../app/interfaces/session-i';
import {
  MockBusKind,
  MockBusMessage,
  publishRoomEvent,
  publishSessionEvent,
  subscribeSession,
} from '../store/supervised-bus';
import { mockStore } from '../store/mock-store';
import {
  appendMessage,
  dismissFlag,
  effectiveSessionStatus,
  endSession,
  findSessionRoom,
  readSupervisedState,
  roomMessages,
  setRoomStatus,
  SupervisedMockState,
  updateSupervisedState,
} from '../store/supervised-store';

const api = environment.apiBaseUrl;
const base = `${api}/supervised-sessions`;
const HEARTBEAT_MS = 5000;

// Same shape as the API's generated codes: six characters without I/O/0/1.
function mockAccessCode(): string {
  const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  return Array.from({ length: 6 }, () => alphabet[Math.floor(Math.random() * alphabet.length)]).join('');
}

function summaryOf(s: SupervisedSessionDetail): SupervisedSessionSummary {
  const { rooms, access_code, join_url, welcome, ...rest } = s;
  void access_code;
  void join_url;
  void welcome;
  return {
    ...rest,
    room_count: rooms.length,
    bound_room_count: rooms.filter((r) => r.bound).length,
    flagged_room_count: rooms.filter((r) => r.flag_count > 0).length,
  };
}

function notFound(): Response {
  return HttpResponse.json({ detail: 'not found' }, { status: 404 });
}

function conflict(detail: string): Response {
  return HttpResponse.json({ detail }, { status: 409 });
}

function sseFrame(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

// What the dashboard receives for one bus message, re-read from the state
// like the API's `_teacher_frame`; null when the target is gone.
function teacherFrame(state: SupervisedMockState, message: MockBusMessage): string | null {
  const session = state.sessions.find((s) => s.id === message.sessionId);
  if (!session) return null;
  if (message.kind === 'session') {
    return sseFrame('session', { status: effectiveSessionStatus(session, new Date()), ended_at: session.ended_at });
  }
  if (message.roomId === null) return null;
  if (message.kind === 'message') {
    const line = roomMessages(state, message.roomId).find((m) => m.id === message.refId);
    return line ? sseFrame('message', { room_id: message.roomId, message: line }) : null;
  }
  if (message.kind === 'flag') {
    const flag = (state.flags[message.roomId] ?? []).find((f) => f.id === message.refId);
    return flag ? sseFrame('flag', { room_id: message.roomId, flag }) : null;
  }
  const room = session.rooms.find((r) => r.id === message.roomId);
  return room ? sseFrame('room', room) : null;
}

// Snapshot, then one event per bus message and a heartbeat; runs until the
// client disconnects, like the API's teacher stream.
function eventStream(sessionId: string, signal: AbortSignal): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream({
    start(controller) {
      const push = (frame: string): void => {
        if (!signal.aborted) controller.enqueue(encoder.encode(frame));
      };
      const unsubscribe = subscribeSession(sessionId, (message, state) => {
        const frame = teacherFrame(state, message);
        if (frame) push(frame);
      });
      const session = readSupervisedState().sessions.find((s) => s.id === sessionId);
      push(sseFrame('snapshot', { session }));
      const heartbeat = setInterval(() => push(sseFrame('heartbeat', { ts: new Date().toISOString() })), HEARTBEAT_MS);
      signal.addEventListener('abort', () => {
        clearInterval(heartbeat);
        unsubscribe();
        controller.close();
      });
    },
  });
  return new HttpResponse(stream, {
    headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
  });
}

function newRoom(sessionId: string, mode: 'named' | 'open', position: number, name: string | null): RoomOut {
  return {
    id: `${sessionId}-room-${position}`,
    position,
    name,
    join_code: `${sessionId}-${position}`,
    access_code: mode === 'named' ? mockAccessCode() : null,
    status: 'open',
    bound: false,
    bound_at: null,
    connected: false,
    message_count: 0,
    last_activity_at: null,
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
  };
}

// Statuses each room action may start from, as in the API's `_transition`.
const TRANSITIONS: Record<string, { from: SessionRoomStatus[]; to: SessionRoomStatus }> = {
  pause: { from: ['open'], to: 'paused' },
  resume: { from: ['paused'], to: 'open' },
  close: { from: ['open', 'paused'], to: 'closed' },
};

interface RoomBusEvent {
  kind: Exclude<MockBusKind, 'session'>;
  sessionId: string;
  roomId: string;
  refId: string | null;
}

type RoomActionResult =
  | { kind: 'missing' }
  | { kind: 'conflict'; detail: string }
  | { kind: 'ok'; body: RoomOut | RoomMessageOut; status: number; event: RoomBusEvent };

export const sessionHandlers = [
  http.get(base, () => HttpResponse.json(readSupervisedState().sessions.map(summaryOf))),

  http.post(base, async ({ request }) => {
    const body = (await request.json()) as SupervisedSessionCreate;
    const id = `sess-${Date.now().toString(36)}`;
    const names = body.rooms.names ?? Array.from({ length: body.rooms.count ?? 1 }, () => null);
    const chatbot = mockStore.getChatbot(body.chatbot_id);
    if (!chatbot) return HttpResponse.json({ detail: 'Chatbot not found' }, { status: 404 });
    const created = updateSupervisedState((state) => {
      const session: SupervisedSessionDetail = {
        id,
        chatbot_id: body.chatbot_id,
        chatbot_name: chatbot.name,
        chatbot_avatar_url: chatbot.branding.avatar_url,
        chatbot_persona_type: chatbot.persona_type,
        title: body.title,
        identification_mode: body.identification_mode,
        language: body.language,
        status: 'active',
        created_at: new Date().toISOString(),
        ends_at: body.ends_at,
        ended_at: null,
        room_count: names.length,
        bound_room_count: 0,
        flagged_room_count: 0,
        join_url: `${window.location.origin}/join`,
        access_code: body.identification_mode === 'open' ? mockAccessCode() : null,
        welcome: body.welcome,
        rooms: names.map((name, i) => newRoom(id, body.identification_mode, i + 1, name)),
      };
      state.sessions.push(session);
      return session;
    });
    return HttpResponse.json(created, { status: 201 });
  }),

  http.get(`${base}/:id`, ({ params }) => {
    const s = readSupervisedState().sessions.find((x) => x.id === params['id']);
    return s ? HttpResponse.json(s) : notFound();
  }),

  http.get(`${base}/:id/events`, ({ params, request }) => {
    const id = params['id'] as string;
    if (!readSupervisedState().sessions.some((s) => s.id === id)) return notFound();
    return eventStream(id, request.signal);
  }),

  http.put(`${base}/:id/welcome`, async ({ params, request }) => {
    const welcome = (await request.json()) as SessionWelcome;
    const result = updateSupervisedState((state) => {
      const s = state.sessions.find((x) => x.id === params['id']);
      if (!s) return null;
      if (effectiveSessionStatus(s, new Date()) === 'ended') return { session: s, updated: false };
      s.welcome = welcome;
      return { session: s, updated: true };
    });
    if (!result) return notFound();
    if (!result.updated) return conflict('Session has ended');
    const { session } = result;
    // Open room pages get the new suggestions at once.
    session.rooms
      .filter((r) => r.status !== 'closed')
      .forEach((r) => publishRoomEvent('room', session.id, r.id, null));
    return HttpResponse.json(session);
  }),

  http.post(`${base}/:id/end`, ({ params }) => {
    const result = updateSupervisedState((state) => {
      const s = state.sessions.find((x) => x.id === params['id']);
      if (!s) return null;
      if (s.status === 'ended') return { session: s, changed: null };
      return { session: s, changed: endSession(state, s, new Date()) };
    });
    if (!result) return notFound();
    if (!result.changed) return conflict('Session already ended');
    result.changed.forEach((r) => publishRoomEvent('room', result.session.id, r.id, null));
    publishSessionEvent(result.session.id);
    return HttpResponse.json(result.session);
  }),

  ...(['pause', 'resume'] as const).map((action) =>
    http.post(`${base}/:id/rooms/${action}`, ({ params }) => {
      const { from, to } = TRANSITIONS[action];
      const result = updateSupervisedState((state) => {
        const s = state.sessions.find((x) => x.id === params['id']);
        if (!s) return null;
        if (effectiveSessionStatus(s, new Date()) === 'ended') return { session: s, changed: null };
        const changed = s.rooms.filter((r) => from.includes(r.status));
        changed.forEach((r) => setRoomStatus(state, r, to, new Date()));
        return { session: s, changed };
      });
      if (!result) return notFound();
      if (!result.changed) return conflict('Session has ended');
      result.changed.forEach((r) => publishRoomEvent('room', result.session.id, r.id, null));
      return HttpResponse.json(result.session);
    })
  ),

  http.post(`${base}/:id/rooms/:roomId/:action`, async ({ params, request }) => {
    const action = params['action'] as string;
    const content = action === 'messages' ? ((await request.json()) as { content: string }).content : '';
    const result = updateSupervisedState((state): RoomActionResult => {
      const found = findSessionRoom(state, params['id'] as string, params['roomId'] as string);
      if (!found) return { kind: 'missing' };
      const { session, room } = found;
      const now = new Date();
      if (effectiveSessionStatus(session, now) === 'ended') return { kind: 'conflict', detail: 'Session has ended' };
      const transition = TRANSITIONS[action];
      if (transition) {
        if (!transition.from.includes(room.status)) {
          return { kind: 'conflict', detail: `Room is ${room.status}, cannot become ${transition.to}` };
        }
        setRoomStatus(state, room, transition.to, now);
        return { kind: 'ok', body: room, status: 200, event: { kind: 'room', sessionId: session.id, roomId: room.id, refId: null } };
      }
      if (action === 'reset-access') {
        room.bound = false;
        room.bound_at = null;
        room.connected = false;
        state.joined = state.joined.filter((code) => code !== room.join_code);
        return {
          kind: 'ok',
          body: room,
          status: 200,
          event: { kind: 'access_revoked', sessionId: session.id, roomId: room.id, refId: null },
        };
      }
      if (action === 'messages') {
        if (room.status === 'closed') return { kind: 'conflict', detail: 'Room is closed' };
        const message = appendMessage(state, room, 'teacher', content.trim(), now);
        return {
          kind: 'ok',
          body: message,
          status: 201,
          event: { kind: 'message', sessionId: session.id, roomId: room.id, refId: message.id },
        };
      }
      return { kind: 'missing' };
    });
    if (result.kind === 'missing') return notFound();
    if (result.kind === 'conflict') return conflict(result.detail);
    publishRoomEvent(result.event.kind, result.event.sessionId, result.event.roomId, result.event.refId);
    return HttpResponse.json(result.body, { status: result.status });
  }),

  http.get(`${base}/:id/rooms/:roomId/messages`, ({ params, request }) => {
    const state = readSupervisedState();
    const found = findSessionRoom(state, params['id'] as string, params['roomId'] as string);
    if (!found) return notFound();
    if (found.room.transcript_deleted_at) {
      return HttpResponse.json({ detail: { code: 'transcript_deleted' } }, { status: 410 });
    }
    const afterSeq = Number(new URL(request.url).searchParams.get('after_seq') ?? '0');
    return HttpResponse.json(roomMessages(state, found.room.id).filter((m) => m.seq > afterSeq));
  }),

  http.get(`${base}/:id/rooms/:roomId/flags`, ({ params }) => {
    const state = readSupervisedState();
    const found = findSessionRoom(state, params['id'] as string, params['roomId'] as string);
    return found ? HttpResponse.json(state.flags[found.room.id] ?? []) : notFound();
  }),

  http.post(`${base}/:id/rooms/:roomId/flags/:flagId/dismiss`, ({ params }) => {
    const result = updateSupervisedState((state) => {
      const found = findSessionRoom(state, params['id'] as string, params['roomId'] as string);
      if (!found) return null;
      const flagExists = (state.flags[found.room.id] ?? []).some((f) => f.id === params['flagId']);
      if (!flagExists) return null;
      return { ...found, changed: dismissFlag(state, found.room, params['flagId'] as string, new Date()) };
    });
    if (!result) return notFound();
    if (result.changed) publishRoomEvent('room', result.session.id, result.room.id, null);
    return HttpResponse.json(result.room);
  }),
];
