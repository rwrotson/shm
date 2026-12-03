import { afterEach, describe, expect, it, vi } from 'vitest';

import type { SetupConfig, StateMessage } from '../../../src/core/types.ts';

const config: SetupConfig = {
  scenes: [{ id: 'a', name: 'A', kind: 'zigbee', devices: ['a_1'] }],
  psu: null,
};

const state = (brightness: number, sequence: number): StateMessage => ({
  zones: {
    a: {
      id: 'a',
      name: 'A',
      kind: 'zigbee',
      devices: ['a_1'],
      active: ['a_1'],
      disabled: [],
      lamps: {},
      preset: null,
      power: true,
      hue: 0,
      saturation: 100,
      brightness,
      effect: null,
      velocity: 50,
      online: true,
      pending: false,
      error: null,
      revision: 0,
    },
  },
  library: { slots: 8, presets: {}, schedule: {} },
  mqtt_connected: true,
  sync: { instance_id: 'first', sequence },
});

class FakeSocket {
  static readonly OPEN = 1;
  static readonly sockets: FakeSocket[] = [];
  readyState = 0;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  close = vi.fn();

  constructor(readonly url: string) {
    FakeSocket.sockets.push(this);
  }

  open(): void {
    this.readyState = FakeSocket.OPEN;
  }

  send(frame: unknown): void {
    this.onmessage?.({ data: JSON.stringify(frame) });
  }
}

const PING = { type: 'ping' };

async function setup() {
  vi.useFakeTimers();
  vi.resetModules();
  FakeSocket.sockets.length = 0;
  const document = Object.assign(new EventTarget(), { visibilityState: 'visible' });
  const window = new EventTarget();
  const fetch = vi.fn((url: string) =>
    Promise.resolve(
      new Response(JSON.stringify(url === '/api/config' ? config : state(70, 9)), {
        headers: { 'X-SHM-Instance-ID': 'first' },
      }),
    ),
  );
  vi.stubGlobal('WebSocket', FakeSocket);
  vi.stubGlobal('location', { protocol: 'http:', host: 'panel' });
  vi.stubGlobal('document', document);
  vi.stubGlobal('window', window);
  vi.stubGlobal('fetch', fetch);
  const modules = {
    ...(await import('../../../src/net/socket.ts')),
    ...(await import('../../../src/state/store.ts')),
    ...(await import('../../../src/state/events.ts')),
  };
  const connection: string[] = [];
  modules.on('connection', ({ text }) => connection.push(text));
  // Connects and renders the first snapshot, then forgets the startup requests and events.
  const start = async () => {
    modules.connect();
    socket(0).open();
    socket(0).send({ type: 'state', ...state(20, 1) });
    await vi.waitFor(() => expect(modules.store.states?.a.brightness).toBe(20));
    expect(connection).toEqual(['CONNECTED']);
    connection.length = 0;
    fetch.mockClear();
    // vi.waitFor advanced the fake clock; restart the silence count from now.
    socket(0).send(PING);
  };
  return { ...modules, connection, document, fetch, start, window };
}

const socket = (index: number): FakeSocket => FakeSocket.sockets[index];

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('socket watchdog', () => {
  it('counts pings as activity but never as snapshots', async () => {
    const { connection, document, start, store, SILENCE_LIMIT_MS } = await setup();
    await start();
    expect(socket(0).url).toBe('ws://panel/api/ws');

    socket(0).onclose?.();
    expect(connection).toEqual(['RECONNECTING']);
    vi.advanceTimersByTime(1500);
    socket(1).open();
    socket(1).send(PING);
    expect(connection).toEqual(['RECONNECTING']);
    expect(store.states?.a.brightness).toBe(20);

    // Pings keep a quiet socket alive (hidden, so the HTTP poll stays out of the way).
    document.visibilityState = 'hidden';
    for (let i = 0; i < 4; i += 1) {
      vi.advanceTimersByTime(SILENCE_LIMIT_MS - 1000);
      socket(1).send(PING);
    }
    expect(socket(1).close).not.toHaveBeenCalled();
    expect(FakeSocket.sockets).toHaveLength(2);

    socket(1).send({ type: 'state', ...state(30, 2) });
    expect(connection).toEqual(['RECONNECTING', 'CONNECTED']);
    expect(store.states?.a.brightness).toBe(30);
  });

  it('abandons a silent socket and reconnects without waiting for close', async () => {
    const { connection, start, SILENCE_LIMIT_MS } = await setup();
    await start();
    vi.advanceTimersByTime(SILENCE_LIMIT_MS - 1);
    expect(socket(0).close).not.toHaveBeenCalled();

    vi.advanceTimersByTime(1);
    const dead = socket(0);
    expect(dead.close).toHaveBeenCalledOnce();
    expect(dead.onmessage).toBeNull();
    expect(dead.onclose).toBeNull();
    expect(connection).toEqual(['RECONNECTING']);

    vi.advanceTimersByTime(1500);
    expect(FakeSocket.sockets).toHaveLength(2);
    // A socket that never opens is abandoned too.
    vi.advanceTimersByTime(SILENCE_LIMIT_MS);
    expect(socket(1).close).toHaveBeenCalledOnce();
    expect(connection).toEqual(['RECONNECTING', 'RECONNECTING']);
    vi.advanceTimersByTime(1500);
    expect(FakeSocket.sockets).toHaveLength(3);
  });

  it('resyncs and checks the socket when the page becomes visible', async () => {
    const { connection, document, fetch, start, store, SILENCE_LIMIT_MS } = await setup();
    await start();

    document.visibilityState = 'hidden';
    document.dispatchEvent(new Event('visibilitychange'));
    expect(fetch).not.toHaveBeenCalled();

    // Timers in a background tab can lag far behind the clock.
    vi.setSystemTime(Date.now() + SILENCE_LIMIT_MS);
    document.visibilityState = 'visible';
    document.dispatchEvent(new Event('visibilitychange'));
    expect(socket(0).close).toHaveBeenCalledOnce();
    expect(connection).toEqual(['RECONNECTING']);
    await vi.waitFor(() => expect(store.states?.a.brightness).toBe(70));
    expect(fetch.mock.calls.map(([url]) => url)).toContain('/api/state');
  });

  it('uses wss over https and ignores frames it cannot apply', async () => {
    const { connect, connection, store } = await setup();
    vi.stubGlobal('location', { protocol: 'https:', host: 'panel' });
    connect();
    const first = socket(0);
    expect(first.url).toBe('wss://panel/api/ws');
    first.send({ type: 'state', ...state(20, 1) });
    first.open();
    first.onmessage?.({ data: 'not json' });
    first.send({ type: 'state', zones: {} });
    first.onclose?.();
    first.onclose?.();
    expect(connection).toEqual(['RECONNECTING']);
    expect(store.states).toBeNull();
    vi.advanceTimersByTime(1500);
    expect(FakeSocket.sockets).toHaveLength(2);
  });

  it('resyncs once when returning fires several events, and on pageshow alone', async () => {
    const { document, fetch, start, window } = await setup();
    await start();
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('pageshow'));
    window.dispatchEvent(new Event('focus'));
    expect(fetch.mock.calls.filter(([url]) => url === '/api/state')).toHaveLength(1);
    expect(socket(0).close).not.toHaveBeenCalled();

    // A restored page whose socket missed more than a ping interval reconnects at once.
    vi.setSystemTime(Date.now() + 20_000);
    window.dispatchEvent(new Event('pageshow'));
    expect(socket(0).close).toHaveBeenCalledOnce();
    expect(fetch.mock.calls.filter(([url]) => url === '/api/state')).toHaveLength(2);
  });

  it('polls the state while visible and connected', async () => {
    const { document, fetch, start, store, POLL_MS } = await setup();
    await start();
    vi.advanceTimersByTime(POLL_MS);
    expect(fetch.mock.calls.map(([url]) => url)).toContain('/api/state');
    await vi.waitFor(() => expect(store.states?.a.brightness).toBe(70));

    fetch.mockClear();
    document.visibilityState = 'hidden';
    vi.advanceTimersByTime(POLL_MS);
    expect(fetch).not.toHaveBeenCalled();
  });
});
