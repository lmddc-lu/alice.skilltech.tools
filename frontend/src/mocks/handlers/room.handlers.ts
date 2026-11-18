import { http, HttpResponse } from 'msw';
import { environment } from '../../environments/environment';
import {
  EntityScore,
  RoomEntryInfo,
  RoomEntryRequest,
  RoomOut,
  RoomPublicInfo,
  SupervisedSessionDetail,
} from '../../app/interfaces/session-i';
import { InterfaceLanguage, LocalizedSuggestions } from '../../app/core/interface-language';
import { pickReplyFromFixture } from '../fixtures/chat-responses.fixture';
import { mockStore } from '../store/mock-store';
import { MockBusMessage, publishRoomEvent, subscribeRoom } from '../store/supervised-bus';
import {
  addFlag,
  appendMessage,
  effectiveSessionStatus,
  findRoomById,
  findRoomByJoinCode,
  readSupervisedState,
  roomMessages,
  SupervisedMockState,
  updateSupervisedState,
} from '../store/supervised-store';

const api = environment.apiBaseUrl;
const base = `${api}/rooms`;
const HEARTBEAT_MS = 5000;

// What a typed code leads to: a named room, or an open session (room null).
interface EntryTarget {
  session: SupervisedSessionDetail;
  room: RoomOut | null;
}

function findEntry(state: SupervisedMockState, accessCode: string): EntryTarget | null {
  const code = accessCode.trim().toUpperCase();
  for (const session of state.sessions) {
    if (session.access_code === code) return { session, room: null };
    const room = session.rooms.find((r) => r.access_code === code);
    if (room) return { session, room };
  }
  return null;
}

function heldRoom(state: SupervisedMockState, target: EntryTarget): RoomOut | null {
  const candidates = target.room ? [target.room] : target.session.rooms;
  return candidates.find((r) => state.joined.includes(r.join_code)) ?? null;
}

function promptSuggestions(session: SupervisedSessionDetail): LocalizedSuggestions {
  return session.welcome.prompt_suggestions ?? mockStore.getChatbot(session.chatbot_id ?? '')?.prompt_suggestions ?? {};
}

// The first message of a fresh room in the student's language, as the API's
// `effective_opening_question`.
function openingQuestion(session: SupervisedSessionDetail, language: InterfaceLanguage): string | null {
  switch (session.welcome.opening_question_source) {
    case 'session':
      return session.welcome.opening_question?.[language] ?? null;
    case 'chatbot':
      return mockStore.getChatbot(session.chatbot_id ?? '')?.opening_question[language] ?? null;
    case 'none':
      return null;
  }
}

function entryInfo(state: SupervisedMockState, target: EntryTarget): RoomEntryInfo {
  return {
    session_title: target.session.title,
    chatbot_name: target.session.chatbot_name,
    branding: { avatar_url: null, accent_color: null, header_color: null, header_logo_url: null },
    identification_mode: target.session.identification_mode,
    room_name: target.room?.name ?? null,
    ends_at: target.session.ends_at,
    requires_pseudonym: target.session.identification_mode === 'open',
    held_join_code: heldRoom(state, target)?.join_code ?? null,
  };
}

function publicInfo(session: SupervisedSessionDetail, room: RoomOut, boundHere: boolean): RoomPublicInfo {
  return {
    join_code: room.join_code,
    session_title: session.title,
    chatbot_name: session.chatbot_name,
    branding: { avatar_url: null, accent_color: null, header_color: null, header_logo_url: null },
    prompt_suggestions: promptSuggestions(session),
    room_name: room.name,
    identification_mode: session.identification_mode,
    status: room.status,
    session_status: effectiveSessionStatus(session, new Date()),
    ends_at: session.ends_at,
    bound_here: boundHere,
  };
}

function refusal(code: string, status: number): Response {
  return HttpResponse.json({ detail: { code } }, { status });
}

// Refusal for a room that cannot be joined or written to, in the API's order.
function roomRefusal(session: SupervisedSessionDetail, room: RoomOut): Response | null {
  if (effectiveSessionStatus(session, new Date()) === 'ended') return refusal('session_ended', 410);
  if (room.status === 'closed') return refusal('room_closed', 409);
  if (room.status === 'paused') return refusal('room_paused', 409);
  return null;
}

function sseFrame(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

function dataLine(payload: unknown): string {
  return `data: ${JSON.stringify(payload)}\n\n`;
}

// What the student page receives for one bus message, re-read from the
// state like the API's `_student_frame`, and whether the stream ends there.
function studentFrame(state: SupervisedMockState, message: MockBusMessage): { frame: string | null; terminal: boolean } {
  if (message.kind === 'access_revoked') return { frame: sseFrame('access_revoked', {}), terminal: true };
  const found = message.roomId ? findRoomById(state, message.roomId) : null;
  if (!found) return { frame: null, terminal: true };
  const { session, room } = found;
  if (message.kind === 'message') {
    const line = roomMessages(state, room.id).find((m) => m.id === message.refId);
    return { frame: line ? sseFrame('message', { room_id: room.id, message: line }) : null, terminal: false };
  }
  if (message.kind === 'flag') {
    const flag = (state.flags[room.id] ?? []).find((f) => f.id === message.refId);
    return {
      frame: flag ? sseFrame('flag', { category: flag.category, message_seq: flag.message_seq }) : null,
      terminal: false,
    };
  }
  const sessionStatus = effectiveSessionStatus(session, new Date());
  return {
    frame: sseFrame('room', {
      status: room.status,
      session_status: sessionStatus,
      ends_at: session.ends_at,
      prompt_suggestions: promptSuggestions(session),
    }),
    terminal: room.status === 'closed' || sessionStatus === 'ended',
  };
}

// Snapshot, then the room's bus messages and a heartbeat. Like the API, the
// stream stops once the room is closed, the session ended or access revoked.
function eventStream(joinCode: string, signal: AbortSignal): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream({
    start(controller) {
      let closed = false;
      const cleanups: (() => void)[] = [];
      const finish = (): void => {
        if (closed) return;
        closed = true;
        cleanups.forEach((cleanup) => cleanup());
        controller.close();
      };
      const push = (frame: string): void => {
        if (!closed && !signal.aborted) controller.enqueue(encoder.encode(frame));
      };
      const state = readSupervisedState();
      const { session, room } = findRoomByJoinCode(state, joinCode)!;
      cleanups.push(
        subscribeRoom(room.id, (message, latest) => {
          const { frame, terminal } = studentFrame(latest, message);
          if (frame) push(frame);
          if (terminal) finish();
        })
      );
      const info = publicInfo(session, room, true);
      push(sseFrame('snapshot', { room: info, messages: roomMessages(state, room.id) }));
      if (info.status === 'closed' || info.session_status === 'ended') {
        finish();
        return;
      }
      const heartbeat = setInterval(() => push(sseFrame('heartbeat', { ts: new Date().toISOString() })), HEARTBEAT_MS);
      cleanups.push(() => clearInterval(heartbeat));
      signal.addEventListener('abort', finish);
    },
  });
  return new HttpResponse(stream, {
    headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
  });
}

// Stand-in for the PII filter: the most specific pattern first, so an IBAN is
// not also read as a phone number. Placeholders follow the API's [TYPE_N].
const PII_PATTERNS: { type: string; pattern: RegExp }[] = [
  { type: 'EMAIL_ADDRESS', pattern: /\S+@\S+/g },
  { type: 'IBAN_CODE', pattern: /\b[A-Z]{2}\d{2}(?: ?\d{4}){3,7}\b/g },
  { type: 'PHONE_NUMBER', pattern: /\b\d{4,}\b/g },
];

interface Redaction {
  masked: string;
  detected: { type: string; surface: string }[];
}

function redact(content: string): Redaction {
  return PII_PATTERNS.reduce<Redaction>(
    (acc, { type, pattern }) => {
      const detected = [...acc.detected];
      let n = 0;
      const masked = acc.masked.replace(pattern, (surface) => {
        detected.push({ type, surface });
        return `[${type}_${++n}]`;
      });
      return { masked, detected };
    },
    { masked: content, detected: [] }
  );
}

export const roomHandlers = [
  http.get(`${base}/entry/:accessCode`, ({ params }) => {
    const state = readSupervisedState();
    const target = findEntry(state, params['accessCode'] as string);
    if (!target) return refusal('room_not_found', 404);
    if (effectiveSessionStatus(target.session, new Date()) === 'ended') return refusal('session_ended', 410);
    return HttpResponse.json(entryInfo(state, target));
  }),

  http.post(`${base}/entry`, async ({ request }) => {
    const body = (await request.json()) as RoomEntryRequest;
    const outcome = updateSupervisedState((state) => {
      const target = findEntry(state, body.access_code);
      if (!target) return { refused: refusal('room_not_found', 404) };
      const { session } = target;
      const held = heldRoom(state, target);
      let room: RoomOut;
      if (held) {
        room = held;
      } else if (target.room) {
        room = target.room;
        if (room.bound) return { refused: roomRefusal(session, room) ?? refusal('room_full', 409) };
      } else {
        if (effectiveSessionStatus(session, new Date()) === 'ended') return { refused: refusal('session_ended', 410) };
        const pseudonym = body.pseudonym?.trim();
        if (!pseudonym) return { refused: refusal('pseudonym_required', 422) };
        // A reset room carrying this pseudonym first, then never-used rooms.
        const free = session.rooms.filter((r) => !r.bound && r.status !== 'closed');
        const own = free.find((r) => r.name?.toLowerCase() === pseudonym.toLowerCase());
        const picked = own ?? free.find((r) => r.name === null);
        if (!picked) return { refused: refusal('session_full', 409) };
        room = picked;
        const refused = roomRefusal(session, room);
        if (refused) return { refused };
        room.name = pseudonym;
      }
      const refused = roomRefusal(session, room);
      if (refused) return { refused };
      const now = new Date();
      room.bound = true;
      room.bound_at = room.bound_at ?? now.toISOString();
      room.connected = true;
      if (held) return { session, room, opener: null, fresh: false };
      state.joined = [...state.joined, room.join_code];
      // The opening question opens a fresh transcript, stored like any answer.
      const question = openingQuestion(session, body.language);
      const opener = question && room.message_count === 0 ? appendMessage(state, room, 'assistant', question, now) : null;
      return { session, room, opener, fresh: true };
    });
    if ('refused' in outcome) return outcome.refused;
    const { session, room, opener, fresh } = outcome;
    if (fresh) publishRoomEvent('room', session.id, room.id, null);
    if (opener) publishRoomEvent('message', session.id, room.id, opener.id);
    return HttpResponse.json(publicInfo(session, room, true));
  }),

  http.get(`${base}/:code`, ({ params }) => {
    const state = readSupervisedState();
    const found = findRoomByJoinCode(state, params['code'] as string);
    if (!found) return refusal('room_not_found', 404);
    return HttpResponse.json(publicInfo(found.session, found.room, state.joined.includes(found.room.join_code)));
  }),

  http.get(`${base}/:code/messages`, ({ params, request }) => {
    const state = readSupervisedState();
    const found = findRoomByJoinCode(state, params['code'] as string);
    if (!found) return refusal('room_not_found', 404);
    if (!state.joined.includes(found.room.join_code)) return refusal('room_access_revoked', 403);
    const afterSeq = Number(new URL(request.url).searchParams.get('after_seq') ?? '0');
    return HttpResponse.json(roomMessages(state, found.room.id).filter((m) => m.seq > afterSeq));
  }),

  http.get(`${base}/:code/events`, ({ params, request }) => {
    const state = readSupervisedState();
    const code = params['code'] as string;
    const found = findRoomByJoinCode(state, code);
    if (!found) return refusal('room_not_found', 404);
    if (!state.joined.includes(found.room.join_code)) return refusal('room_access_revoked', 403);
    return eventStream(code, request.signal);
  }),

  http.post(`${base}/:code/chat/stream`, async ({ params, request }) => {
    const body = (await request.json()) as { content: string; pii_choice: 'mask' | 'keep' | null };
    const redaction = redact(body.content);
    // A message with personal data is refused until the student chose to
    // mask or keep it; the flag reports every detection whatever the choice.
    const outcome = updateSupervisedState((state) => {
      const found = findRoomByJoinCode(state, params['code'] as string);
      if (!found) return { refused: refusal('room_not_found', 404) };
      if (!state.joined.includes(found.room.join_code)) return { refused: refusal('room_access_revoked', 403) };
      const { session, room } = found;
      const refused = roomRefusal(session, room);
      if (refused) return { refused };
      if (!mockStore.getChatbot(session.chatbot_id ?? '')) return { refused: refusal('chatbot_unavailable', 409) };
      if (redaction.detected.length > 0 && !body.pii_choice) {
        return {
          refused: HttpResponse.json(
            { detail: { code: 'pii_confirmation_required', detected: redaction.detected } },
            { status: 409 }
          ),
        };
      }
      const now = new Date();
      const stored = body.pii_choice === 'keep' ? body.content : redaction.masked;
      const student = appendMessage(state, room, 'student', stored, now);
      const entities: EntityScore[] = redaction.detected.map((d) => ({
        type: d.type,
        score: 0.99,
        masked: body.pii_choice !== 'keep',
      }));
      const flag = entities.length > 0 ? addFlag(state, room, student, entities, now) : null;
      return { session, room, student, flag };
    });
    if ('refused' in outcome) return outcome.refused;
    const { session, room, student, flag } = outcome;
    publishRoomEvent('message', session.id, room.id, student.id);
    if (flag) publishRoomEvent('flag', session.id, room.id, flag.id);

    const reply = pickReplyFromFixture(body.content, true);
    const encoder = new TextEncoder();
    const stream = new ReadableStream({
      start(controller) {
        if (flag) {
          controller.enqueue(
            encoder.encode(dataLine({ flag: { category: flag.category, message_seq: student.seq } }))
          );
        }
        let i = 0;
        const tick = (): void => {
          if (request.signal.aborted) return;
          if (i < reply.tokens.length) {
            controller.enqueue(encoder.encode(dataLine({ choices: [{ delta: { content: reply.tokens[i] } }] })));
            i++;
            setTimeout(tick, 30);
            return;
          }
          // A room closed and purged during the stream drops the answer, as
          // the API does.
          const answer = updateSupervisedState((state) => {
            const current = findRoomByJoinCode(state, room.join_code);
            if (!current || current.room.transcript_deleted_at) return null;
            return appendMessage(state, current.room, 'assistant', reply.tokens.join(''), new Date());
          });
          if (answer) publishRoomEvent('message', session.id, room.id, answer.id);
          if (reply.citations?.length) {
            controller.enqueue(encoder.encode(dataLine({ citations: reply.citations })));
          }
          controller.enqueue(encoder.encode(dataLine({ choices: [{ delta: {}, finish_reason: 'stop' }] })));
          controller.close();
        };
        tick();
      },
    });
    return new HttpResponse(stream, {
      headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
    });
  }),
];
