import { readSupervisedState, SupervisedMockState } from './supervised-store';

// Stand-in for the API's valkey event bus: a supervised-session change is
// announced to every tab of this browser (BroadcastChannel) and to the tab
// that made it. A message says what changed and carries the state as the
// publisher wrote it: another tab may still read the previous localStorage
// value for a few milliseconds, so listeners build events from that copy.

export type MockBusKind = 'room' | 'message' | 'flag' | 'session' | 'access_revoked';

export interface MockBusMessage {
  kind: MockBusKind;
  sessionId: string;
  // null for session-level changes, which only reach the dashboard
  roomId: string | null;
  // the message or flag id for `message` and `flag`
  refId: string | null;
}

interface MockBusEnvelope {
  message: MockBusMessage;
  state: SupervisedMockState;
}

type Listener = (message: MockBusMessage, state: SupervisedMockState) => void;

const channel = new BroadcastChannel('mock-supervised-bus');
const listeners = new Set<Listener>();

function deliver(envelope: MockBusEnvelope): void {
  listeners.forEach((listener) => listener(envelope.message, envelope.state));
}

channel.onmessage = (event: MessageEvent<MockBusEnvelope>) => deliver(event.data);

// Call after the change is written: the envelope carries the current state.
function publish(message: MockBusMessage): void {
  const envelope = { message, state: readSupervisedState() };
  deliver(envelope);
  channel.postMessage(envelope);
}

export function publishRoomEvent(
  kind: Exclude<MockBusKind, 'session'>,
  sessionId: string,
  roomId: string,
  refId: string | null
): void {
  publish({ kind, sessionId, roomId, refId });
}

export function publishSessionEvent(sessionId: string): void {
  publish({ kind: 'session', sessionId, roomId: null, refId: null });
}

// The dashboard channel: every change of the session, room-level included.
export function subscribeSession(sessionId: string, listener: Listener): () => void {
  const filtered: Listener = (m, state) => m.sessionId === sessionId && listener(m, state);
  listeners.add(filtered);
  return () => listeners.delete(filtered);
}

// The student channel: room-level changes of one room.
export function subscribeRoom(roomId: string, listener: Listener): () => void {
  const filtered: Listener = (m, state) => m.roomId === roomId && listener(m, state);
  listeners.add(filtered);
  return () => listeners.delete(filtered);
}
