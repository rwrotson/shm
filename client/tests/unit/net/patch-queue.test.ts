import { afterEach, expect, it, vi } from 'vitest';

import type { SceneState, SetupConfig, StateMessage } from '../../../src/core/types.ts';

const config: SetupConfig = {
  scenes: [{ id: 'a', name: 'A', kind: 'zigbee', devices: ['a_1'] }],
  psu: null,
};

async function setup() {
  vi.resetModules();
  vi.useFakeTimers({ toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout'] });
  const { startPatchQueue } = await import('../../../src/net/patch-queue.ts');
  const { request } = await import('../../../src/net/library.ts');
  const { load } = await import('../../../src/net/sync.ts');
  const { changeScene, store } = await import('../../../src/state/store.ts');
  const { on } = await import('../../../src/state/events.ts');
  const scene: SceneState = {
    id: 'a',
    name: 'A',
    kind: 'zigbee',
    devices: ['a_1'],
    active: ['a_1'],
    disabled: [],
    preset: null,
    power: true,
    hue: 0,
    saturation: 100,
    brightness: 30,
    effect: null,
    velocity: 50,
    online: true,
    pending: false,
    error: null,
    revision: 0,
  };
  let saved = 60;
  const sent = vi.fn<(entry: { verb: string; error: string | null }) => void>();
  on('sent', sent);
  const firstPatch = Promise.withResolvers<void>();
  const presetCommand = Promise.withResolvers<void>();
  const calls: [method: string, value: number][] = [];
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit): Promise<Response> => {
    if (url === '/api/config') return Response.json(config);
    if (url === '/api/state') {
      return Response.json({
        zones: { a: scene },
        mqtt_connected: true,
        sync: { instance_id: 'demo', sequence: scene.revision },
      } satisfies StateMessage);
    }
    if (init?.method === 'PATCH') {
      if (typeof init.body !== 'string') throw new Error('Expected a JSON body');
      const { brightness } = JSON.parse(init.body) as { brightness: number };
      calls.push(['PATCH', brightness]);
      if (brightness === 31) await firstPatch.promise;
      Object.assign(scene, { brightness, preset: null });
    } else {
      const method = init?.method;
      if (method !== 'PUT' && method !== 'POST') throw new Error(`Unexpected request: ${url}`);
      calls.push([method, scene.brightness]);
      await presetCommand.promise;
      if (method === 'PUT') saved = scene.brightness;
      else Object.assign(scene, { brightness: saved, preset: 1 });
    }
    scene.revision += 1;
    return Response.json(scene);
  });
  startPatchQueue();
  await load();
  return {
    request,
    changeScene,
    store,
    calls,
    firstPatch,
    presetCommand,
    saved: () => saved,
    sent,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it('logs a failed LOAD and releases later edits', async () => {
  const { request, changeScene, calls, presetCommand, sent } = await setup();
  const preset = request('a', 'POST', '/presets/1/load', undefined, 'load=01', { ordered: true });
  changeScene('a', { brightness: 34 });
  expect(calls).toEqual([['POST', 30]]);

  presetCommand.reject(new TypeError('Failed to fetch'));
  await expect(preset).resolves.toBe(false);
  await vi.advanceTimersByTimeAsync(0);
  expect(calls).toEqual([
    ['POST', 30],
    ['PATCH', 34],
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
  changeScene('a', { brightness: 31 });
  changeScene('a', { brightness: 32 });
  const preset = request('a', test.method, test.path, undefined, 'slot 1', { ordered: true });
  if (test.later) {
    changeScene('a', { brightness: 33 });
    changeScene('a', { brightness: 34 });
  }
  await vi.advanceTimersByTimeAsync(100);
  expect(calls).toEqual([['PATCH', 31]]);

  firstPatch.resolve();
  await vi.advanceTimersByTimeAsync(100);
  const throughPreset = [
    ['PATCH', 31],
    ['PATCH', 32],
    [test.method, 32],
  ];
  expect(calls).toEqual(throughPreset);

  presetCommand.resolve();
  await expect(preset).resolves.toBe(true);
  await vi.advanceTimersByTimeAsync(1000);
  expect(calls).toEqual(test.later ? [...throughPreset, ['PATCH', 34]] : throughPreset);
  expect(store.states?.a.brightness).toBe(test.brightness);
  expect(saved()).toBe(test.saved);
  expect(sent.mock.calls.map(([entry]) => entry.verb)).toEqual(calls.map(([method]) => method));
});
