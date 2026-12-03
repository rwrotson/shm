import { afterEach, expect, it, vi } from 'vitest';

import { sceneState, setupConfig, stateMessage } from '../../support/state.ts';

const config = setupConfig;

async function setup(createReply: () => Response) {
  vi.resetModules();
  const { createScheduleEntry } = await import('../../../src/net/library.ts');
  const { load } = await import('../../../src/net/sync.ts');
  const state = stateMessage({
    zones: { a: sceneState({ brightness: 30 }) },
    library: { slots: 8, max_schedule: 6, name_length: 12, presets: { a: {} }, schedule: {} },
    instance_id: 'demo',
  });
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
