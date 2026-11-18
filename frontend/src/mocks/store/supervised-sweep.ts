import { RoomOut, SupervisedSessionDetail } from '../../app/interfaces/session-i';
import { MockBusMessage, publishRoomEvent, publishSessionEvent } from './supervised-bus';
import { endSession, readSupervisedState, roomMessages, storeSummary, updateSupervisedState } from './supervised-store';

// Stand-in for the API's background sweeps (session expiry, then the summary
// LLM call): a closed room gets its summary this long after closing.
const SUMMARY_DELAY_MS = 4000;
const SWEEP_INTERVAL_MS = 1000;

function isExpired(session: SupervisedSessionDetail, now: Date): boolean {
  return session.status === 'active' && new Date(session.ends_at) <= now;
}

function isSummaryDue(room: RoomOut, now: Date): boolean {
  return (
    room.summary_status === 'pending' &&
    room.closed_at !== null &&
    now.getTime() - new Date(room.closed_at).getTime() >= SUMMARY_DELAY_MS
  );
}

// One pass of the API's background sweeps: end sessions past their end time
// and summarise rooms closed long enough ago. The state is only written when
// something is due, and bus messages go out after the write, so listeners
// read the new state.
function sweep(): void {
  const now = new Date();
  const due = readSupervisedState().sessions.some(
    (s) => isExpired(s, now) || s.rooms.some((r) => isSummaryDue(r, now))
  );
  if (!due) return;
  const events = updateSupervisedState((state) => {
    const out: MockBusMessage[] = [];
    state.sessions
      .filter((s) => isExpired(s, now))
      .forEach((s) => {
        endSession(state, s, now).forEach((r) =>
          out.push({ kind: 'room', sessionId: s.id, roomId: r.id, refId: null })
        );
        out.push({ kind: 'session', sessionId: s.id, roomId: null, refId: null });
      });
    state.sessions.forEach((s) =>
      s.rooms
        .filter((r) => isSummaryDue(r, now))
        .forEach((r) => {
          const count = roomMessages(state, r.id).length;
          storeSummary(
            state,
            r,
            {
              questions: ['Résumé simulé.'],
              topics: [`${count} messages échangés dans cette salle.`],
              difficulties: [],
              flagged: [],
              follow_up: [],
            },
            now
          );
          out.push({ kind: 'room', sessionId: s.id, roomId: r.id, refId: null });
        })
    );
    return out;
  });
  events.forEach((e) =>
    e.roomId === null ? publishSessionEvent(e.sessionId) : publishRoomEvent('room', e.sessionId, e.roomId, null)
  );
}

// Every tab sweeps; a second pass over the same change finds nothing to do.
export function startSupervisedSweep(): void {
  setInterval(sweep, SWEEP_INTERVAL_MS);
}
