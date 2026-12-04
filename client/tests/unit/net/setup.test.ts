import { afterEach, describe, expect, it, vi } from 'vitest';

import { sceneState, setupConfig, stateMessage } from '../../support/state.ts';

type Call = { url: string; method: string; instance: string | null; body: unknown };

// A server on instance `demo` that answers PATCH /api/setup/scenes/a with `reply`.
async function setup(reply: (call: Call, calls: Call[]) => Response | Promise<Response>) {
  vi.resetModules();
  const sync = await import('../../../src/net/sync.ts');
  const setupModule = await import('../../../src/net/setup.ts');
  const { store } = await import('../../../src/state/store.ts');
  const { on } = await import('../../../src/state/events.ts');
  const calls: Call[] = [];
  const sent =
    vi.fn<(entry: { verb: string; body: string | null; error: string | null }) => void>();
  on('sent', sent);
  let instance = 'demo';
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit): Promise<Response> => {
    if (url === '/api/config') return Response.json(setupConfig);
    if (url === '/api/state')
      return Response.json(stateMessage({ zones: { a: sceneState() }, instance_id: instance }));
    const call = {
      url,
      method: init?.method ?? 'GET',
      instance: new Headers(init?.headers).get('X-SHM-Instance-ID'),
      body: typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined,
    };
    calls.push(call);
    return reply(call, calls);
  });
  await sync.load();
  return { ...setupModule, store, calls, sent, setInstance: (next: string) => (instance = next) };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('editScene', () => {
  it('sends the edit with the instance of the rendered setup and logs it', async () => {
    const { editScene, calls, sent } = await setup(() => Response.json(setupConfig));
    await expect(editScene('a', { name: 'Hall' }, 'name=HALL')).resolves.toBe(true);
    expect(calls).toEqual([
      { url: '/api/setup/scenes/a', method: 'PATCH', instance: 'demo', body: { name: 'Hall' } },
    ]);
    expect(sent).toHaveBeenCalledWith(
      expect.objectContaining({ verb: 'PATCH', body: 'name=HALL', error: null }),
    );
  });

  it('drops queued edits made against the old instance after a rebuild', async () => {
    const { editScene, store, calls, setInstance } = await setup(() => {
      setInstance('rebuilt');
      return Response.json(setupConfig, { headers: { 'X-SHM-Instance-ID': 'rebuilt' } });
    });
    const first = editScene('a', { name: 'One' }, 'one');
    const second = editScene('a', { name: 'Two' }, 'two');
    await expect(first).resolves.toBe(true);
    // The second edit was made against the old instance: it is never sent.
    await expect(second).resolves.toBe(false);
    expect(calls.map((call) => call.body)).toEqual([{ name: 'One' }]);
    // The panel followed the rebuild: later edits go to the new instance.
    expect(store.mutationTarget?.instance).toBe('rebuilt');
  });

  it('shows the server detail on a validation error and keeps the instance', async () => {
    const { editScene, store, sent } = await setup(() =>
      Response.json({ detail: 'Lamp belongs to another scene' }, { status: 422 }),
    );
    await expect(editScene('a', { lamps: ['x'] }, 'lamps')).resolves.toBe(false);
    expect(sent).toHaveBeenCalledWith(
      expect.objectContaining({ error: 'Lamp belongs to another scene' }),
    );
    expect(store.mutationTarget?.instance).toBe('demo');
  });

  it('does not replay a conflicting edit', async () => {
    const { editScene, store, calls } = await setup(() =>
      Response.json(
        { detail: 'Wrong instance' },
        { status: 409, headers: { 'X-SHM-Instance-ID': 'other' } },
      ),
    );
    await expect(editScene('a', { name: 'One' }, 'one')).resolves.toBe(false);
    expect(calls).toHaveLength(1);
    expect(store.mutationTarget).toBeNull();
    await expect(editScene('a', { name: 'Two' }, 'two')).resolves.toBe(false);
    expect(calls).toHaveLength(1);
  });

  it('ignores an unknown scene', async () => {
    const { editScene, calls } = await setup(() => Response.json(setupConfig));
    await expect(editScene('nope', { name: 'X' }, 'x')).resolves.toBe(false);
    expect(calls).toHaveLength(0);
  });
});

describe('createScene', () => {
  const created = {
    ...setupConfig,
    scenes: [...setupConfig.scenes, { ...setupConfig.scenes[0], id: 'hall' }],
  };

  it('posts the name and kind with the instance, announces the new scene and logs without a scene', async () => {
    const { createScene, store, calls, sent } = await setup(() => Response.json(created));
    const { on } = await import('../../../src/state/events.ts');
    const announced = vi.fn();
    on('created', announced);
    await expect(createScene('Hall', 'zigbee')).resolves.toBe('hall');
    expect(calls).toEqual([
      {
        url: '/api/setup/scenes',
        method: 'POST',
        instance: 'demo',
        body: { name: 'Hall', kind: 'zigbee' },
      },
    ]);
    expect(store.openScene).toBe('hall');
    expect(announced).toHaveBeenCalledWith('hall');
    expect(sent).toHaveBeenCalledWith(
      expect.objectContaining({ id: null, verb: 'POST', error: null }),
    );
  });

  it('shows the server detail and opens nothing on a refusal', async () => {
    const { createScene, store, sent } = await setup(() =>
      Response.json({ detail: 'At most 9 scenes' }, { status: 422 }),
    );
    await expect(createScene('Hall', 'strip')).resolves.toBeNull();
    expect(store.openScene).toBeNull();
    expect(sent).toHaveBeenCalledWith(expect.objectContaining({ error: 'At most 9 scenes' }));
  });

  it('does not replay after a conflict', async () => {
    const { createScene, store, calls } = await setup(() =>
      Response.json(
        { detail: 'Wrong instance' },
        { status: 409, headers: { 'X-SHM-Instance-ID': 'other' } },
      ),
    );
    await expect(createScene('Hall', 'zigbee')).resolves.toBeNull();
    await expect(createScene('Again', 'zigbee')).resolves.toBeNull();
    expect(calls).toHaveLength(1);
    expect(store.mutationTarget).toBeNull();
  });
});

describe('deleteScene and orderScenes', () => {
  it('deletes through the scene queue with the instance', async () => {
    const { deleteScene, calls, sent } = await setup(() => Response.json(setupConfig));
    await expect(deleteScene('a')).resolves.toBe(true);
    expect(calls).toEqual([
      { url: '/api/setup/scenes/a', method: 'DELETE', instance: 'demo', body: undefined },
    ]);
    expect(sent).toHaveBeenCalledWith(expect.objectContaining({ verb: 'DELETE', error: null }));
    await expect(deleteScene('nope')).resolves.toBe(false);
    expect(calls).toHaveLength(1);
  });

  it('puts the new order and retires the instance once the server rebuilt', async () => {
    const { orderScenes, calls, store, setInstance } = await setup(() => {
      setInstance('rebuilt');
      return Response.json(setupConfig, { headers: { 'X-SHM-Instance-ID': 'rebuilt' } });
    });
    await expect(orderScenes(['a'], 'a')).resolves.toBe(true);
    expect(calls).toEqual([
      { url: '/api/setup/order', method: 'PUT', instance: 'demo', body: { ids: ['a'] } },
    ]);
    expect(store.mutationTarget?.instance).toBe('rebuilt');
  });

  it('reports a refused delete', async () => {
    const { deleteScene, sent } = await setup(() =>
      Response.json({ detail: 'The setup needs a scene' }, { status: 422 }),
    );
    await expect(deleteScene('a')).resolves.toBe(false);
    expect(sent).toHaveBeenCalledWith(
      expect.objectContaining({ error: 'The setup needs a scene' }),
    );
  });
});

describe('loadDevices', () => {
  const unavailable = () =>
    Response.json({ detail: 'Zigbee bridge is unavailable' }, { status: 503 });

  it('retries while the bridge answers 503', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    const devices = [{ name: 'l1', ieee: '0x1', model: 'M', scene: null }];
    const { loadDevices, calls } = await setup((_call, all) =>
      all.length < 3 ? unavailable() : Response.json(devices),
    );
    const result = loadDevices(() => true);
    await vi.runAllTimersAsync();
    await expect(result).resolves.toEqual({ ok: true, devices });
    expect(calls.map((call) => call.url)).toEqual(['/api/devices', '/api/devices', '/api/devices']);
  });

  it('gives up after repeated 503 and fails at once on other errors', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    const unavailableList = await setup(unavailable);
    const waiting = unavailableList.loadDevices(() => true);
    await vi.runAllTimersAsync();
    await expect(waiting).resolves.toEqual({ ok: false, message: 'Zigbee bridge is unavailable' });
    const broken = await setup(() => Response.json({ detail: 'Boom' }, { status: 500 }));
    await expect(broken.loadDevices(() => true)).resolves.toEqual({ ok: false, message: 'Boom' });
    expect(broken.calls).toHaveLength(1);
  });

  it('stops when the picker is closed', async () => {
    const { loadDevices, calls } = await setup(unavailable);
    await expect(loadDevices(() => false)).resolves.toMatchObject({ ok: false });
    expect(calls).toHaveLength(0);
  });
});
