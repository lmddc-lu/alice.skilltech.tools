import { Component, signal } from '@angular/core';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';

import { SseConnection, connectEventSource, parseTaggedEvent } from './event-source';

type Listener = (event: MessageEvent<string>) => void;

// Stand-in for the browser EventSource: records listeners and lets tests
// deliver events and errors by hand.
class FakeEventSource {
  static instances: FakeEventSource[] = [];
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  readyState = FakeEventSource.CONNECTING;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  listeners = new Map<string, Listener[]>();

  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }

  addEventListener(name: string, listener: Listener): void {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), listener]);
  }

  emit(name: string, data: string): void {
    for (const listener of this.listeners.get(name) ?? []) {
      listener(new MessageEvent<string>(name, { data }));
    }
  }

  open(): void {
    this.readyState = FakeEventSource.OPEN;
    this.onopen?.();
  }

  close(): void {
    this.closed = true;
    this.readyState = FakeEventSource.CLOSED;
  }
}

interface Tagged {
  type: string;
  data: { n: number };
}

@Component({ selector: 'app-sse-host', template: '' })
class HostComponent {
  url = signal<string | null>('/api/v2/test/events');
  received: Tagged[] = [];
  connection: SseConnection = connectEventSource<Tagged>(
    () => this.url(),
    ['room', 'message'],
    parseTaggedEvent,
    (event) => this.received.push(event),
    1000,
    100
  );
}

describe('connectEventSource', () => {
  let realEventSource: typeof EventSource;

  beforeEach(() => {
    realEventSource = window.EventSource;
    FakeEventSource.instances = [];
    (window as unknown as { EventSource: unknown }).EventSource = FakeEventSource;
    TestBed.configureTestingModule({ imports: [HostComponent] });
  });

  afterEach(() => {
    window.EventSource = realEventSource;
  });

  it('opens the source, dispatches named events and closes on destroy', () => {
    const fixture = TestBed.createComponent(HostComponent);
    fixture.detectChanges();
    const source = FakeEventSource.instances[0];
    expect(source.url).toBe('/api/v2/test/events');
    expect([...source.listeners.keys()]).toEqual(['heartbeat', 'room', 'message']);

    source.open();
    expect(fixture.componentInstance.connection.status()).toBe('open');

    source.emit('room', '{"n": 1}');
    expect(fixture.componentInstance.received).toEqual([{ type: 'room', data: { n: 1 } }]);

    fixture.destroy();
    expect(source.closed).toBeTrue();
  });

  it('delivers every event of a burst, not only the last one', () => {
    const fixture = TestBed.createComponent(HostComponent);
    fixture.detectChanges();
    const source = FakeEventSource.instances[0];
    source.open();

    // a room joined and its opening question arrive back to back
    source.emit('room', '{"n": 1}');
    source.emit('message', '{"n": 2}');
    expect(fixture.componentInstance.received.map((e) => e.type)).toEqual(['room', 'message']);
    fixture.destroy();
  });

  it('reopens the stream when heartbeats stop arriving', fakeAsync(() => {
    const fixture = TestBed.createComponent(HostComponent);
    fixture.detectChanges();
    const first = FakeEventSource.instances[0];
    first.open();

    tick(900);
    first.emit('heartbeat', '{}');
    tick(900);
    expect(FakeEventSource.instances.length).toBe(1);

    tick(200);
    fixture.detectChanges();
    expect(first.closed).toBeTrue();
    expect(FakeEventSource.instances.length).toBe(2);
    fixture.destroy();
  }));

  it('retries a stream the browser gave up on after an HTTP error', fakeAsync(() => {
    const fixture = TestBed.createComponent(HostComponent);
    fixture.detectChanges();
    const first = FakeEventSource.instances[0];

    // e.g. a 502 from the proxy while the API restarts
    first.close();
    first.onerror?.();
    expect(fixture.componentInstance.connection.status()).toBe('reconnecting');

    tick(100);
    fixture.detectChanges();
    expect(FakeEventSource.instances.length).toBe(2);
    fixture.destroy();
  }));

  it('reconnects at once when the tab comes back with the stream down', () => {
    const fixture = TestBed.createComponent(HostComponent);
    fixture.detectChanges();
    const first = FakeEventSource.instances[0];
    first.onerror?.();

    spyOnProperty(document, 'visibilityState').and.returnValue('visible');
    document.dispatchEvent(new Event('visibilitychange'));
    fixture.detectChanges();
    expect(first.closed).toBeTrue();
    expect(FakeEventSource.instances.length).toBe(2);

    // an open stream is left alone
    FakeEventSource.instances[1].open();
    document.dispatchEvent(new Event('visibilitychange'));
    fixture.detectChanges();
    expect(FakeEventSource.instances.length).toBe(2);
    fixture.destroy();
  });

  it('stays closed while the url is null', () => {
    const fixture = TestBed.createComponent(HostComponent);
    fixture.componentInstance.url.set(null);
    fixture.detectChanges();
    expect(FakeEventSource.instances.length).toBe(0);
    expect(fixture.componentInstance.connection.status()).toBe('closed');
    fixture.destroy();
  });
});
