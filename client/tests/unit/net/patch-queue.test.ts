import { afterEach, expect, it, vi } from 'vitest';

import type { Preset, ScenePatch, StateMessage } from '../../../src/core/types.ts';
import { applyPatch, part1, sceneState, setupConfig, stateMessage } from '../../support/state.ts';

const config = setupConfig;

async function setup({ groupIncomplete = false } = {}) {
  vi.resetModules();
  vi.useFakeTimers({ toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout'] });
  const { startPatchQueue } = await import('../../../src/net/patch-queue.ts');
  const { request } = await import('../../../src/net/library.ts');
  const { applyState, load } = await import('../../../src/net/sync.ts');
  const { cardState, changeScene, store } = await import('../../../src/state/store.ts');
  const { on } = await import('../../../src/state/events.ts');
  const scene = sceneState({ brightness: 30, online: !groupIncomplete });
  let saved: Preset | undefined = {
    name: null,
    state: { power: scene.power, devices: { d1: { ...part1(scene), brightness: 60 } } },
  };
  const sent = vi.fn<(entry: { verb: string; error: string | null }) => void>();
  on('sent', sent);
  const firstPatch = Promise.withResolvers<void>();
  const presetCommand = Promise.withResolvers<void>();
  const calls: (
    | [method: 'PATCH', patch: ScenePatch]
    | [method: 'PUT' | 'POST', value: number]
    | [method: 'DELETE']
  )[] = [];
  let current = scene;
  let instance = 'demo';
  let configReply: Promise<Response> | undefined;
  const snapshot = (): StateMessage =>
    stateMessage({
      zones: { a: current },
      library: {
        slots: 8,
        max_schedule: 6,
        name_length: 12,
        presets: { a: saved ? { 1: saved } : {} },
        schedule: {},
      },
      instance_id: instance,
      sequence: current.revision,
    });
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit): Promise<Response> => {
    if (url === '/api/config') return configReply ?? Response.json(config);
    if (url === '/api/state') return Response.json(snapshot());
    const scene = current;
    const target = new Headers(init?.headers).get('X-SHM-Instance-ID');
    expect(target).toBe(instance);
    if (init?.method === 'PATCH') {
      if (typeof init.body !== 'string') throw new Error('Expected a JSON body');
      const patch = JSON.parse(init.body) as ScenePatch;
      calls.push(['PATCH', patch]);
      if (patch.parts?.['1']?.brightness === 31) await firstPatch.promise;
      if (!scene.online && (patch.disabled === undefined || Object.keys(patch).length !== 1)) {
        return Response.json({ detail: 'Zigbee group is not ready' }, { status: 503 });
      }
      applyPatch(scene, patch);
      scene.preset = null;
      if (patch.disabled) {
        scene.active = scene.active.filter((device) => !scene.disabled.includes(device));
        scene.online = !groupIncomplete || scene.disabled.includes('a_1');
      }
    } else if (init?.method === 'DELETE' && url === '/api/zones/a/presets/1') {
      calls.push(['DELETE']);
      saved = undefined;
    } else {
      const method = init?.method;
      if (method !== 'PUT' && method !== 'POST') throw new Error(`Unexpected request: ${url}`);
      calls.push([method, scene.parts[0].brightness]);
      await presetCommand.promise;
      if (method === 'PUT')
        saved = { name: null, state: { power: scene.power, devices: { d1: part1(scene) } } };
      else if (saved) {
        applyPatch(scene, { parts: { 1: { brightness: saved.state.devices.d1?.brightness } } });
        scene.preset = 1;
      } else return Response.json({ detail: 'Preset slot is empty' }, { status: 404 });
    }
    scene.revision += 1;
    return Response.json(scene);
  });
  startPatchQueue();
  await load();
  return {
    request,
    cardState,
    changeScene,
    store,
    calls,
    firstPatch,
    presetCommand,
    saved: () => saved?.state.devices.d1?.brightness,
    sent,
    restart(this: void, configResponse: Promise<Response>) {
      instance = 'restarted';
      current = { ...scene, parts: [{ ...part1(scene), brightness: 70 }], revision: 0 };
      configReply = configResponse;
      applyState(snapshot());
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it('cancels old PATCH and SAVE batches and gates input until same-setup config matches', async () => {
  const { request, changeScene, store, calls, firstPatch, sent, restart } = await setup();
  const originalSetup = store.setup;
  changeScene('a', { 'parts.1.brightness': 31 });
  changeScene('a', { 'parts.1.brightness': 32 });
  const save = request('a', 'PUT', '/presets/1', {}, 'slot 1', { ordered: true });

  const configReply = Promise.withResolvers<Response>();
  restart(configReply.promise);
  await expect(save).resolves.toBe(false);
  changeScene('a', { 'parts.1.brightness': 33 });
  await expect(request('a', 'POST', '/schedule', {}, 'TIME edit')).resolves.toBe(false);
  expect(store.states?.a.parts[0]!.brightness).toBe(32);
  expect(calls).toEqual([['PATCH', { parts: { 1: { brightness: 31 } } }]]);

  configReply.resolve(Response.json(config, { headers: { 'X-SHM-Instance-ID': 'restarted' } }));
  await vi.advanceTimersByTimeAsync(0);
  expect(store.setup).toBe(originalSetup);
  expect(store.states?.a.parts[0]!.brightness).toBe(70);
  changeScene('a', { 'parts.1.brightness': 71 });
  firstPatch.resolve();
  await vi.advanceTimersByTimeAsync(100);
  expect(calls).toEqual([
    ['PATCH', { parts: { 1: { brightness: 31 } } }],
    ['PATCH', { parts: { 1: { brightness: 71 } } }],
  ]);
  expect(store.states?.a.parts[0]!.brightness).toBe(71);
  expect(sent).toHaveBeenCalledTimes(1);
});

it('logs a failed LOAD and releases later edits', async () => {
  const { request, changeScene, calls, presetCommand, sent } = await setup();
  const preset = request('a', 'POST', '/presets/1/load', undefined, 'load=01', { ordered: true });
  changeScene('a', { 'parts.1.brightness': 34 });
  expect(calls).toEqual([['POST', 30]]);

  presetCommand.reject(new TypeError('Failed to fetch'));
  await expect(preset).resolves.toBe(false);
  await vi.advanceTimersByTimeAsync(0);
  expect(calls).toEqual([
    ['POST', 30],
    ['PATCH', { parts: { 1: { brightness: 34 } } }],
  ]);
  expect(sent.mock.calls.map(([{ verb, error }]) => [verb, error])).toEqual([
    ['POST', 'Network error reaching the light server'],
    ['PATCH', null],
  ]);
});

it.each([
  { method: 'PUT', path: '/presets/1', later: true, brightness: 34, saved: 32 },
  { method: 'POST', path: '/presets/1/load', later: false, brightness: 60, saved: 60 },
  { method: 'POST', path: '/presets/1/load', later: true, brightness: 34, saved: 60 },
])('runs $method between older and later PATCH batches (later edits: $later)', async (test) => {
  const { request, changeScene, store, calls, firstPatch, presetCommand, saved, sent } =
    await setup();
  changeScene('a', { 'parts.1.brightness': 31 });
  changeScene('a', { 'parts.1.brightness': 32 });
  const preset = request('a', test.method, test.path, undefined, 'slot 1', { ordered: true });
  if (test.later) {
    changeScene('a', { 'parts.1.brightness': 33 });
    changeScene('a', { 'parts.1.brightness': 34 });
  }
  await vi.advanceTimersByTimeAsync(100);
  expect(calls).toEqual([['PATCH', { parts: { 1: { brightness: 31 } } }]]);

  firstPatch.resolve();
  await vi.advanceTimersByTimeAsync(100);
  const throughPreset = [
    ['PATCH', { parts: { 1: { brightness: 31 } } }],
    ['PATCH', { parts: { 1: { brightness: 32 } } }],
    [test.method, 32],
  ];
  expect(calls).toEqual(throughPreset);

  presetCommand.resolve();
  await expect(preset).resolves.toBe(true);
  await vi.advanceTimersByTimeAsync(1000);
  expect(calls).toEqual(
    test.later
      ? [...throughPreset, ['PATCH', { parts: { 1: { brightness: 34 } } }]]
      : throughPreset,
  );
  expect(store.states?.a.parts[0]!.brightness).toBe(test.brightness);
  expect(saved()).toBe(test.saved);
  expect(sent.mock.calls.map(([entry]) => entry.verb)).toEqual(calls.map(([method]) => method));
});

it('keeps a confirmed DEL behind an earlier PATCH and SAVE to the same slot', async () => {
  const { cardState, changeScene, store, calls, firstPatch, presetCommand } = await setup();
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe = vi.fn();
      unobserve = vi.fn();
    },
  );
  const { save } = await import('../../../src/features/scenes/screens/slots.ts');
  const button = { dataset: { slot: '1' } } as unknown as HTMLElement;
  const nameInput = { value: 'eve' };
  const context = {
    id: 'a',
    scene: config.scenes[0],
    state: store.states!.a,
    card: cardState('a'),
    library: store.library,
    element: { querySelector: () => nameInput } as unknown as HTMLElement,
    redraw: vi.fn(),
  };
  context.card.saveName = nameInput.value;

  changeScene('a', { 'parts.1.brightness': 31 });
  await save.actions.save(button, context);
  const overwrite = save.actions.save(button, context);
  await save.actions.delete(button, context);
  const deletion = save.actions.delete(button, context);
  expect(calls).toEqual([['PATCH', { parts: { 1: { brightness: 31 } } }]]);

  firstPatch.resolve();
  presetCommand.resolve();
  await Promise.all([overwrite, deletion]);
  expect(calls).toEqual([['PATCH', { parts: { 1: { brightness: 31 } } }], ['PUT', 31], ['DELETE']]);
  expect(store.library.presets.a[1]).toBeUndefined();
  expect(context.card.saveName).toBe('');
  expect(nameInput.value).toBe('');
});

it('applies CONF when pending brightness edits fail for an incomplete Zigbee group', async () => {
  const { changeScene, store, calls, firstPatch, sent } = await setup({ groupIncomplete: true });
  changeScene('a', { 'parts.1.brightness': 31 });
  changeScene('a', { 'parts.1.brightness': 32 });
  changeScene('a', { disabled: ['a_1'] });
  expect(calls).toEqual([['PATCH', { parts: { 1: { brightness: 31 } } }]]);

  firstPatch.resolve();
  await vi.advanceTimersByTimeAsync(1200);
  expect(calls).toEqual([
    ['PATCH', { parts: { 1: { brightness: 31 } } }],
    ['PATCH', { parts: { 1: { brightness: 32 } } }],
    ['PATCH', { disabled: ['a_1'] }],
  ]);
  expect(sent.mock.calls.map(([entry]) => entry.error)).toEqual([
    'Zigbee group is not ready',
    'Zigbee group is not ready',
    null,
  ]);
  expect(store.states?.a).toMatchObject({
    parts: [{ brightness: 30 }],
    disabled: ['a_1'],
    active: [],
    online: true,
  });
});

it('keeps individual CONF edits in order with merged edits, SAVE and LOAD', async () => {
  const { request, changeScene, calls, firstPatch, presetCommand } = await setup();
  changeScene('a', { 'parts.1.brightness': 31 });
  changeScene('a', { 'parts.1.brightness': 32 });
  changeScene('a', { 'parts.1.brightness': 33 });
  changeScene('a', { disabled: ['a_1'] });
  changeScene('a', { disabled: [] });
  const save = request('a', 'PUT', '/presets/1', {}, 'slot 1', { ordered: true });
  changeScene('a', { 'parts.1.brightness': 34 });
  const load = request('a', 'POST', '/presets/1/load', undefined, 'slot 1', { ordered: true });
  changeScene('a', { disabled: ['a_1'] });
  changeScene('a', { 'parts.1.brightness': 35 });
  changeScene('a', { 'parts.1.brightness': 36 });

  firstPatch.resolve();
  presetCommand.resolve();
  await vi.advanceTimersByTimeAsync(300);
  await expect(save).resolves.toBe(true);
  await expect(load).resolves.toBe(true);
  expect(calls).toEqual([
    ['PATCH', { parts: { 1: { brightness: 31 } } }],
    ['PATCH', { parts: { 1: { brightness: 33 } } }],
    ['PATCH', { disabled: ['a_1'] }],
    ['PATCH', { disabled: [] }],
    ['PUT', 33],
    ['PATCH', { parts: { 1: { brightness: 34 } } }],
    ['POST', 34],
    ['PATCH', { disabled: ['a_1'] }],
    ['PATCH', { parts: { 1: { brightness: 36 } } }],
  ]);
});
