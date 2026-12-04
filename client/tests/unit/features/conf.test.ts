import { afterEach, describe, expect, it, vi } from 'vitest';

import type { SetupConfig } from '../../../src/core/types.ts';
import { sceneState } from '../../support/state.ts';

const config: SetupConfig = {
  scenes: [
    {
      id: 'z',
      name: 'Z',
      kind: 'zigbee',
      devices: ['l1', 'l2', 'l3'],
      subscenes: [['l1', 'l2', 'l3']],
    },
    {
      id: 's',
      name: 'S',
      kind: 'strip',
      devices: ['s_1', 's_2'],
      subscenes: [['s_1', 's_2']],
      leds: 150,
      strips: [
        { id: 's_1', leds: 100 },
        { id: 's_2', leds: 50 },
      ],
      current_limit_ma: 8000,
    },
  ],
  psu: { rating_ma: 10000, meter_max_ma: 12000, scenes: ['s'] },
};

async function setup() {
  vi.resetModules();
  vi.useFakeTimers();
  // Node has no CSS.escape; the fake elements ignore the selector, so identity is enough.
  vi.stubGlobal('CSS', { escape: (value: string) => value });
  // The screen module imports the whole-pixel observer; the actions under test never draw.
  vi.stubGlobal(
    'ResizeObserver',
    vi.fn(
      class {
        observe = vi.fn();
        unobserve = vi.fn();
        disconnect = vi.fn();
      },
    ),
  );
  const editScene = vi.fn<(id: string, edit: unknown, text: string) => Promise<boolean>>(() =>
    Promise.resolve(true),
  );
  const loadDevices = vi.fn();
  const deleteScene = vi.fn<(id: string) => Promise<boolean>>(() => Promise.resolve(true));
  const orderScenes = vi.fn<(ids: string[], moved: string) => Promise<boolean>>(() =>
    Promise.resolve(true),
  );
  vi.doMock('../../../src/net/setup.ts', () => ({
    editScene,
    loadDevices,
    deleteScene,
    orderScenes,
  }));
  const { conf } = await import('../../../src/features/scenes/screens/conf.ts');
  const store = await import('../../../src/state/store.ts');
  store.applySetupConfig(config);
  const context = (id: string, value = '') => {
    const scene = store.scenes.get(id)!;
    const redraw = vi.fn();
    return {
      id,
      scene,
      state: sceneState({ id, devices: scene.devices, disabled: [] }),
      card: store.cardState(id),
      library: store.store.library,
      element: { querySelector: () => null } as unknown as HTMLElement,
      redraw,
      button: (dataset: Record<string, string>) =>
        ({ dataset, value }) as unknown as HTMLInputElement,
    };
  };
  return { conf, editScene, loadDevices, deleteScene, orderScenes, context, store };
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.doUnmock('../../../src/net/setup.ts');
});

describe('CONF actions', () => {
  it('moves a lamp up or down in the MASK order and ignores the ends', async () => {
    const { conf, editScene, context } = await setup();
    const ctx = context('z');
    await conf.actions.down(ctx.button({ device: 'l1' }), ctx);
    expect(editScene).toHaveBeenLastCalledWith('z', { lamps: ['l2', 'l1', 'l3'] }, 'lamp 1>2');
    await conf.actions.up(ctx.button({ device: 'l3' }), ctx);
    expect(editScene).toHaveBeenLastCalledWith('z', { lamps: ['l1', 'l3', 'l2'] }, 'lamp 3>2');
    editScene.mockClear();
    await conf.actions.up(ctx.button({ device: 'l1' }), ctx);
    await conf.actions.down(ctx.button({ device: 'l3' }), ctx);
    expect(editScene).not.toHaveBeenCalled();
  });

  it('asks DELETE? first, confirms with a second press and lets the question expire', async () => {
    const { conf, editScene, context } = await setup();
    const ctx = context('z');
    const del = ctx.button({ device: 'l2' });
    await conf.actions.remove(del, ctx);
    expect(editScene).not.toHaveBeenCalled();
    expect(ctx.card.armed).toEqual({ action: 'delete', slot: 2 });
    await conf.actions.remove(del, ctx);
    expect(editScene).toHaveBeenCalledWith('z', { lamps: ['l1', 'l3'] }, 'lamp-02');
    expect(ctx.card.armed).toBeNull();
    await conf.actions.remove(del, ctx);
    vi.advanceTimersByTime(4000);
    expect(ctx.card.armed).toBeNull();
    expect(ctx.redraw).toHaveBeenCalled();
  });

  it('moves the column one place and ignores the ends', async () => {
    const { conf, orderScenes, context } = await setup();
    const first = context('z');
    await conf.actions['scene-left'](first.button({}), first);
    expect(orderScenes).not.toHaveBeenCalled();
    await conf.actions['scene-right'](first.button({}), first);
    expect(orderScenes).toHaveBeenCalledWith(['s', 'z'], 'z');
    orderScenes.mockClear();
    const last = context('s');
    await conf.actions['scene-right'](last.button({}), last);
    expect(orderScenes).not.toHaveBeenCalled();
    await conf.actions['scene-left'](last.button({}), last);
    expect(orderScenes).toHaveBeenCalledWith(['s', 'z'], 's');
  });

  it('deletes the scene only after DELETE? and lets the question expire', async () => {
    const { conf, deleteScene, context } = await setup();
    const ctx = context('z');
    await conf.actions['scene-delete'](ctx.button({}), ctx);
    expect(deleteScene).not.toHaveBeenCalled();
    expect(ctx.card.armed).toEqual({ action: 'delete', slot: 0 });
    await conf.actions['scene-delete'](ctx.button({}), ctx);
    expect(deleteScene).toHaveBeenCalledWith('z');
    expect(ctx.card.armed).toBeNull();
    await conf.actions['scene-delete'](ctx.button({}), ctx);
    vi.advanceTimersByTime(4000);
    expect(ctx.card.armed).toBeNull();
  });

  it('deletes a strip after DELETE?', async () => {
    const { conf, editScene, context } = await setup();
    const ctx = context('s');
    const del = ctx.button({ strip: 's_2' });
    await conf.actions.remove(del, ctx);
    await conf.actions.remove(del, ctx);
    expect(editScene).toHaveBeenCalledWith('s', { strips: [{ id: 's_1', leds: 100 }] }, 'strip-02');
  });

  it('adds a strip with a free id and the picked lamp at the end', async () => {
    const { conf, editScene, context } = await setup();
    const strip = context('s');
    await conf.actions.add(strip.button({}), strip);
    expect(editScene).toHaveBeenLastCalledWith(
      's',
      { strips: [...(strip.scene as { strips: object[] }).strips, { id: 's_3', leds: 60 }] },
      'strip+03',
    );
    const lamp = context('z');
    await conf.actions.pick(lamp.button({ device: 'free' }), lamp);
    expect(editScene).toHaveBeenLastCalledWith(
      'z',
      { lamps: ['l1', 'l2', 'l3', 'free'] },
      'lamp+04',
    );
    expect(lamp.card.picker).toBeNull();
  });

  it('opens the picker with the free lamps and closes it on Esc', async () => {
    const { conf, loadDevices, context } = await setup();
    const devices = [{ name: 'free', ieee: null, model: null, scene: null }];
    loadDevices.mockResolvedValue({ ok: true, devices });
    const ctx = context('z');
    await conf.actions.add(ctx.button({}), ctx);
    expect(ctx.card.picker).toEqual({ devices, message: 'LOADING...' });
    expect(conf.escape!(ctx as never)).toBe(true);
    expect(ctx.card.picker).toBeNull();
    expect(conf.escape!(ctx as never)).toBe(false);
  });

  it('shows the bridge error in the picker', async () => {
    const { conf, loadDevices, context } = await setup();
    loadDevices.mockResolvedValue({ ok: false, message: 'Zigbee bridge is unavailable' });
    const ctx = context('z');
    await conf.actions.add(ctx.button({}), ctx);
    expect(ctx.card.picker).toEqual({ devices: null, message: 'ZIGBEE BRIDGE IS UNAVAILABLE' });
  });

  it('renames only a changed non-empty name', async () => {
    const { conf, editScene, context } = await setup();
    const same = context('z', 'Z');
    await conf.actions.rename(same.button({}), same);
    const empty = context('z', '  ');
    await conf.actions.rename(empty.button({}), empty);
    expect(editScene).not.toHaveBeenCalled();
    const next = context('z', ' Hall ');
    await conf.actions.rename(next.button({}), next);
    expect(editScene).toHaveBeenCalledWith('z', { name: 'Hall' }, 'name=HALL');
  });

  it('commits LED count and limit, rejecting what is not a number', async () => {
    const { conf, editScene, context } = await setup();
    const leds = context('s', '120');
    await conf.actions.leds(leds.button({ strip: 's_1' }), leds);
    expect(editScene).toHaveBeenLastCalledWith(
      's',
      {
        strips: [
          { id: 's_1', leds: 120 },
          { id: 's_2', leds: 50 },
        ],
      },
      'strip=01 leds=120',
    );
    const limit = context('s', '');
    await conf.actions.limit(limit.button({}), limit);
    expect(editScene).toHaveBeenLastCalledWith('s', { current_limit_ma: null }, 'limit=NONE');
    editScene.mockClear();
    const unchanged = context('s', '100');
    await conf.actions.leds(unchanged.button({ strip: 's_1' }), unchanged);
    const bad = context('s', '12x');
    await conf.actions.leds(bad.button({ strip: 's_1' }), bad);
    await conf.actions.limit(bad.button({}), bad);
    expect(editScene).not.toHaveBeenCalled();
    expect(bad.redraw).toHaveBeenCalledTimes(2);
  });

  it('toggles the PSU feed', async () => {
    const { conf, editScene, context } = await setup();
    const ctx = context('s');
    await conf.actions.psu(ctx.button({}), ctx);
    expect(editScene).toHaveBeenCalledWith('s', { psu: false }, 'psu=OFF');
  });
});
