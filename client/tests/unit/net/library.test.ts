import { afterEach, expect, it, vi } from 'vitest';

import type { SetupConfig, StateMessage } from '../../../src/core/types.ts';

const config: SetupConfig = {
  scenes: [{ id: 'a', name: 'A', kind: 'zigbee', devices: ['a_1'] }],
  psu: null,
};

async function setup(createReply: () => Response) {
  vi.resetModules();
  const { createScheduleEntry } = await import('../../../src/net/library.ts');
  const { load } = await import('../../../src/net/sync.ts');
  const state: StateMessage = {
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
        brightness: 30,
        effect: null,
        velocity: 50,
        online: true,
        pending: false,
        error: null,
        revision: 0,
      },
    },
    library: { slots: 8, presets: { a: {} }, schedule: {} },
    mqtt_connected: true,
    sync: { instance_id: 'demo', sequence: 0 },
  };
  vi.stubGlobal('fetch', (url: string, init?: RequestInit): Promise<Response> => {
    if (url === '/api/config') return Promise.resolve(Response.json(config));
    if (url === '/api/state') return Promise.resolve(Response.json(state));
    expect(init?.method).toBe('POST');
    expect(url).toBe('/api/zones/a/schedule');
    return Promise.resolve(createReply());
  });
  await load();
  return createScheduleEntry;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const body = { time: '07:00' } as never;

it('returns the id of a created schedule entry', async () => {
  const create = await setup(() => Response.json({ id: 'entry-1' }));
  await expect(create('a', body, 'TIME add', 'key-1')).resolves.toEqual({
    ok: true,
    value: 'entry-1',
  });
});

it('reports a malformed create response as a failure', async () => {
  const create = await setup(() => Response.json({}));
  await expect(create('a', body, 'TIME add', 'key-2')).resolves.toMatchObject({ ok: false });
});
