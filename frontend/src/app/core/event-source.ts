import { Signal, effect, signal, untracked } from '@angular/core';

export type SseStatus = 'connecting' | 'open' | 'reconnecting' | 'closed';

export interface SseConnection {
  readonly status: Signal<SseStatus>;
}

// Name of the keep-alive event the API sends when nothing else happened.
export const HEARTBEAT_EVENT = 'heartbeat';

// Opens a same-origin EventSource whenever `url()` is non-null and keeps it
// alive while the calling component lives. Must be called in an injection
// context (a constructor), like the polling effects elsewhere in the app.
//
// Every parsed event goes to `onEvent` as it arrives. A signal holding the
// latest event would drop all but the last of a burst (a room joined then its
// opening question, a message then its flag) before any effect ran.
//
// The browser reconnects on its own when the server drops the connection,
// but not in two cases this helper covers, so that coming back always ends
// in a live stream:
// - a dead TCP connection never fires an error: a watchdog rebuilds the
//   stream when neither an event nor a heartbeat arrived for `watchdogMs`
//   (also when a new stream never opens);
// - an HTTP error status (a 502 while the API restarts) makes the browser
//   give up for good: the stream is rebuilt after `retryMs`.
// A tab coming back to the foreground, or the network coming back, rebuilds
// a stream that is not open right away instead of waiting for a timer.
// Every (re)connect gets a fresh snapshot from the server, so nothing has to
// be replayed here.
export function connectEventSource<T>(
  url: () => string | null,
  eventNames: readonly string[],
  parse: (name: string, data: string) => T | null,
  onEvent: (event: T) => void,
  watchdogMs: number,
  retryMs: number
): SseConnection {
  const status = signal<SseStatus>('closed');
  // Bumped to make the effect below rebuild the connection.
  const generation = signal(0);

  effect((onCleanup) => {
    const target = url();
    generation();
    if (!target) {
      untracked(() => status.set('closed'));
      return;
    }

    const source = new EventSource(target);
    untracked(() => status.set('connecting'));
    let timer: ReturnType<typeof setTimeout> | null = null;

    const reconnect = () => {
      status.set('reconnecting');
      source.close();
      generation.update((n) => n + 1);
    };
    const reconnectIn = (delayMs: number) => {
      if (timer !== null) clearTimeout(timer);
      timer = setTimeout(reconnect, delayMs);
    };
    const reconnectIfDown = () => {
      if (document.visibilityState === 'visible' && status() !== 'open') reconnect();
    };

    reconnectIn(watchdogMs);
    source.onopen = () => {
      status.set('open');
      reconnectIn(watchdogMs);
    };
    source.onerror = () => {
      status.set('reconnecting');
      // CLOSED means the browser gave up (an HTTP error status); otherwise it
      // is already retrying and the watchdog stays in charge.
      if (source.readyState === EventSource.CLOSED) reconnectIn(retryMs);
    };
    source.addEventListener(HEARTBEAT_EVENT, () => reconnectIn(watchdogMs));
    for (const name of eventNames) {
      source.addEventListener(name, (event: MessageEvent<string>) => {
        reconnectIn(watchdogMs);
        const parsed = parse(name, event.data);
        if (parsed !== null) onEvent(parsed);
      });
    }
    document.addEventListener('visibilitychange', reconnectIfDown);
    window.addEventListener('online', reconnectIfDown);

    onCleanup(() => {
      if (timer !== null) clearTimeout(timer);
      document.removeEventListener('visibilitychange', reconnectIfDown);
      window.removeEventListener('online', reconnectIfDown);
      source.close();
    });
  });

  return { status: status.asReadonly() };
}

// Parses an event's JSON body into a tagged union member. Returns null (and
// logs) for a body that is not JSON so one bad frame never breaks the stream.
export function parseTaggedEvent<T>(name: string, data: string): T | null {
  try {
    return { type: name, data: JSON.parse(data) } as T;
  } catch (err) {
    console.error(`Unreadable SSE event "${name}":`, err);
    return null;
  }
}
