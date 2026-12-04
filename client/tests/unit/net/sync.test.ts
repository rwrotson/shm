import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Library, SceneState, StateMessage } from '../../../src/core/types.ts';
import { part1, sceneState, setupConfig, stateMessage } from '../../support/state.ts';

const scene = (brightness: number): SceneState => sceneState({ brightness });

const config = setupConfig;
const versioned = (brightness: number, sequence: number, instance_id = 'first'): StateMessage =>
  stateMessage({ zones: { a: scene(brightness) }, sequence, instance_id });

const deferred = <T>() => {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
};
const json = (body: unknown) => new Response(JSON.stringify(body));

async function setup() {
  vi.resetModules();
  return {
    ...(await import('../../../src/net/sync.ts')),
    ...(await import('../../../src/state/store.ts')),
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('snapshot reconciliation', () => {
  it('uses the first socket snapshot before config and ignores a late GET', async () => {
    const { applyState, load, store } = await setup();
    const configReply = deferred<Response>();
    const getReply = deferred<Response>();
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => (url === '/api/config' ? configReply.promise : getReply.promise)),
    );
    const startup = load();
    applyState(versioned(20, 2));
    expect(store.states).toBeNull();
    configReply.resolve(json(config));
    await vi.waitFor(() => expect(store.states?.a.parts[0]!.brightness).toBe(20));
    getReply.resolve(json(versioned(10, 1)));
    await startup;
    expect(store.states?.a.parts[0]!.brightness).toBe(20);
  });

  it('prefers the active socket, switches after reconnect, and discards the retired instance', async () => {
    const { applySetupConfig, applyState, load, socketClosed, store } = await setup();
    applySetupConfig(config);
    applyState(versioned(20, 9));
    const reply = deferred<Response>();
    const fetch = vi
      .fn((url: string) => (url === '/api/config' ? Promise.resolve(json(config)) : reply.promise))
      .mockResolvedValueOnce(json(versioned(40, 0, 'next')));
    vi.stubGlobal('fetch', fetch);
    await load();
    expect(store.states?.a.parts[0]!.brightness).toBe(20);
    const old = load();
    socketClosed();
    applyState(versioned(40, 0, 'next'));
    reply.resolve(json(versioned(25, 10)));
    await old;
    expect(store.states?.a.parts[0]!.brightness).toBe(40);
    socketClosed();
    fetch.mockResolvedValueOnce(json(versioned(50, 0, 'third')));
    await load();
    expect(store.states?.a.parts[0]!.brightness).toBe(50);
  });

  it('drops an older GET snapshot and a GET overtaken by the socket', async () => {
    const { applySetupConfig, applyState, load, store } = await setup();
    applySetupConfig(config);
    const old = deferred<Response>();
    const second = deferred<Response>();
    const third = deferred<Response>();
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockReturnValueOnce(old.promise)
        .mockReturnValueOnce(second.promise)
        .mockReturnValueOnce(third.promise),
    );
    const firstRead = load();
    const secondRead = load();
    second.resolve(json(versioned(20, 2)));
    await secondRead;
    old.resolve(json(versioned(10, 1)));
    await firstRead;
    expect(store.states?.a.parts[0]!.brightness).toBe(20);
    const thirdRead = load();
    applyState(versioned(40, 4));
    third.resolve(json(versioned(30, 3)));
    await thirdRead;
    expect(store.states?.a.parts[0]!.brightness).toBe(40);
  });

  it('takes the last received fader value one second after release with no new frame', async () => {
    const { applySetupConfig, applyState, heldFields, releaseFaders, store } = await setup();
    vi.useFakeTimers();
    applySetupConfig(config);
    applyState(versioned(10, 1));
    heldFields.add('a:parts.1.brightness');
    applyState(versioned(20, 2));
    expect(store.states?.a.parts[0]!.brightness).toBe(10);
    expect(store.serverStates?.a.parts[0]!.brightness).toBe(20);
    releaseFaders();
    await vi.advanceTimersByTimeAsync(999);
    expect(store.states?.a.parts[0]!.brightness).toBe(10);
    await vi.advanceTimersByTimeAsync(1);
    expect(store.states?.a.parts[0]!.brightness).toBe(20);
  });

  it('keeps the newer edit when an old PATCH fails and waits for the acknowledged revision', async () => {
    const { applySetupConfig, applyState, changeScene, finishEdits, localEdits, store } =
      await setup();
    vi.useFakeTimers();
    applySetupConfig(config);
    applyState(versioned(10, 1));
    changeScene('a', { 'parts.1.brightness': 20 });
    const first = localEdits.get('a')!;
    changeScene('a', { 'parts.1.brightness': 30 });
    const second = localEdits.get('a')!;
    finishEdits('a', first);
    expect(store.states?.a.parts[0]!.brightness).toBe(30);
    finishEdits('a', second, { instance: 'first', revision: 3 });
    applyState(versioned(15, 2));
    const confirmed = versioned(35, 3);
    confirmed.zones.a.revision = 3;
    const fetch = vi.fn().mockResolvedValueOnce(json(confirmed));
    vi.stubGlobal('fetch', fetch);
    await vi.advanceTimersByTimeAsync(999);
    expect(store.states?.a.parts[0]!.brightness).toBe(30);
    await vi.advanceTimersByTimeAsync(1);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(store.states?.a.parts[0]!.brightness).toBe(35);
  });

  it('drops old acknowledgements when a new instance sends a full snapshot', async () => {
    const { applySetupConfig, applyState, changeScene, finishEdits, localEdits, store } =
      await setup();
    vi.useFakeTimers();
    applySetupConfig(config);
    applyState(versioned(10, 1));
    changeScene('a', { 'parts.1.brightness': 30 });
    finishEdits('a', localEdits.get('a')!, { instance: 'first', revision: 3 });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json(config)));
    applyState(versioned(50, 0, 'next'));
    await vi.advanceTimersByTimeAsync(0);
    expect(store.states?.a.parts[0]!.brightness).toBe(50);
    expect(store.setup).toBe(config);
  });

  it('ignores a config response superseded by another server restart', async () => {
    const { applySetupConfig, applyState, store } = await setup();
    vi.useFakeTimers();
    const old = deferred<Response>();
    const current = deferred<Response>();
    const renamed = {
      ...config,
      scenes: [{ ...config.scenes[0], name: 'Current' }],
    };
    vi.stubGlobal(
      'fetch',
      vi.fn().mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise),
    );
    applySetupConfig(config);
    applyState(versioned(10, 1));
    applyState(versioned(20, 1, 'second'));
    applyState(versioned(30, 1, 'third'));
    expect(store.states?.a.parts[0]!.brightness).toBe(10);
    current.resolve(json(renamed));
    await vi.advanceTimersByTimeAsync(0);
    expect(store.states?.a.parts[0]!.brightness).toBe(30);
    old.resolve(json(config));
    await vi.advanceTimersByTimeAsync(0);
    expect(store.setup).toEqual(renamed);
  });

  it('retries a config response whose instance differs from the buffered snapshot', async () => {
    const { applySetupConfig, applyState, store } = await setup();
    vi.useFakeTimers();
    const stampedConfig = (id: string) =>
      new Response(JSON.stringify(config), { headers: { 'X-SHM-Instance-ID': id } });
    const fetch = vi
      .fn((url: string) =>
        Promise.resolve(
          url === '/api/config' ? stampedConfig('next') : json(versioned(30, 2, 'next')),
        ),
      )
      .mockResolvedValueOnce(stampedConfig('first'));
    vi.stubGlobal('fetch', fetch);
    applySetupConfig(config);
    applyState(versioned(10, 1));
    applyState(versioned(20, 1, 'next'));
    await vi.advanceTimersByTimeAsync(0);
    expect(store.states?.a.parts[0]!.brightness).toBe(10);
    expect(store.mutationTarget).toBeNull();
    await vi.advanceTimersByTimeAsync(1500);
    expect(store.states?.a.parts[0]!.brightness).toBe(30);
    expect(store.setup).toBe(config);
    expect(store.mutationTarget?.instance).toBe('next');
  });
});

describe('library reconciliation', () => {
  it.each([
    {
      path: '/presets/1',
      method: 'PUT',
      library: {
        slots: 8,
        max_schedule: 6,
        name_length: 12,
        presets: {
          a: { '1': { name: 'NIGHT', state: { power: true, devices: { d1: part1(scene(30)) } } } },
        },
        schedule: {},
      },
    },
    {
      path: '/schedule',
      method: 'POST',
      library: {
        slots: 8,
        max_schedule: 6,
        name_length: 12,
        presets: {},
        schedule: {
          a: [{ id: 'one', time: '21:00', days: [0], action: { power: false }, enabled: true }],
        },
      },
    },
  ] satisfies { path: string; method: string; library: Library }[])(
    'reloads the library after a timeout writing $path',
    async ({ path, method, library }) => {
      const { applySetupConfig, applyState, store } = await setup();
      const { request } = await import('../../../src/net/library.ts');
      vi.useFakeTimers();
      applySetupConfig(config);
      applyState(versioned(10, 1));
      const fetch = vi
        .fn<typeof globalThis.fetch>()
        .mockImplementationOnce(
          (_url, options) =>
            new Promise<Response>((_, reject) => {
              options?.signal?.addEventListener(
                'abort',
                () => reject(new DOMException('Aborted', 'AbortError')),
                { once: true },
              );
            }),
        )
        .mockResolvedValueOnce(json({ ...versioned(10, 2), library }));
      vi.stubGlobal('fetch', fetch);

      const saved = request('a', method, path, {}, 'library edit');
      await vi.advanceTimersByTimeAsync(3000);
      await expect(saved).resolves.toBe(false);
      expect(fetch.mock.calls.map(([url]) => url)).toEqual([`/api/zones/a${path}`, '/api/state']);
      expect(store.library).toEqual(library);
    },
  );
});
