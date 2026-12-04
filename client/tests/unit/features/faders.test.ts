// src/features/scenes/faders.ts: the CTRL faders of a scene with several parts. Each spec edits its own
// part; the edit keys are `parts.<n>.<field>`, and LAMP mode edits the lamp only in the lamp's part.
import { describe, expect, it, vi } from 'vitest';

import type { SetupConfig } from '../../../src/core/types.ts';
import { sceneState, stateMessage } from '../../support/state.ts';

const config: SetupConfig = {
  scenes: [
    {
      id: 'a',
      name: 'A',
      kind: 'zigbee',
      devices: ['a_1', 'a_2', 'a_3'],
      subscenes: [['a_1', 'a_2'], ['a_3']],
    },
  ],
  psu: null,
};

async function setup() {
  vi.resetModules();
  const s = {
    ...(await import('../../../src/features/scenes/faders.ts')),
    ...(await import('../../../src/net/sync.ts')),
    ...(await import('../../../src/state/store.ts')),
  };
  s.applySetupConfig(config);
  const state = sceneState({ devices: ['a_1', 'a_2', 'a_3'], active: ['a_1', 'a_2', 'a_3'] });
  state.parts = [
    { hue: 10, saturation: 100, brightness: 50 },
    { hue: 200, saturation: 20, brightness: 80 },
  ];
  s.applyState(stateMessage({ zones: { a: state }, sequence: 1 }));
  return s;
}

describe('part-aware CTRL faders', () => {
  it('has one set of fields per part, each spec carrying its part', async () => {
    const { cardFaders, faderKey } = await setup();
    const specs = cardFaders(2);
    expect(specs.filter((spec) => spec.field === 'hue').map((spec) => spec.part)).toEqual([1, 2]);
    expect(specs.filter((spec) => spec.field === 'mask')).toHaveLength(1);
    expect(cardFaders(1).filter((spec) => spec.field !== 'mask')).toHaveLength(5);
    expect(faderKey('hue', 1)).toBe('hue');
    expect(faderKey('hue', 2)).toBe('hue:2');
  });

  it('shows each part its own values and sends only that part', async () => {
    const { applyCardFader, cardFaders, cardState, store, localEdits } = await setup();
    const context = { id: 'a', state: store.states!.a, card: cardState('a') };
    const view = (field: string, part: number) =>
      cardFaders(2)
        .find((spec) => spec.field === field && spec.part === part)!
        .view(context).text;
    expect(view('brightness', 1)).toBe('64');
    expect(view('brightness', 2)).toBe('102');
    applyCardFader('a', 'saturation', 40, 2);
    expect(Object.keys(localEdits.get('a')!)).toEqual(['parts.2.saturation']);
    applyCardFader('a', 'hue', 30);
    expect(Object.keys(localEdits.get('a')!).sort()).toEqual(['parts.1.hue', 'parts.2.saturation']);
  });

  it('holds the key of the fader that is pressed, per column', async () => {
    const { heldField } = await setup();
    expect(heldField('a', 'hue', 2)).toBe('parts.2.hue');
    expect(heldField('a', 'brightness', 1)).toBe('parts.1.brightness');
    expect(heldField('a', 'mask')).toBe('active');
  });

  it('edits the own values of the lamp only in the lamp column in LAMP mode', async () => {
    const { applyCardFader, cardFaders, cardState, heldField, localEdits, store } = await setup();
    const card = cardState('a');
    card.lampMode = true;
    // The cursor starts on lamp 1 (part 1): its column edits the lamp, column 2 still the part.
    expect(heldField('a', 'hue', 1)).toBe('lamps');
    expect(heldField('a', 'hue', 2)).toBe('parts.2.hue');
    expect(heldField('a', 'velocity', 1)).toBe('parts.1.velocity');
    applyCardFader('a', 'hue', 64, 1);
    expect(Object.keys(localEdits.get('a')!)).toEqual(['lamps']);
    applyCardFader('a', 'hue', 64, 2);
    expect(Object.keys(localEdits.get('a')!).sort()).toEqual(['lamps', 'parts.2.hue']);
    // The lamp column now shows the lamp's own hue, the other column its part's.
    const context = { id: 'a', state: store.states!.a, card };
    const hue = (part: number) =>
      cardFaders(2)
        .find((spec) => spec.field === 'hue' && spec.part === part)!
        .view(context).position;
    expect(hue(1)).toBe(64);
    expect(hue(2)).toBe(64);
    expect(store.states!.a.parts[0].hue).toBe(10);
  });

  it('keeps a held column against a remote update while the other column takes it', async () => {
    const { applyState, heldFields, store } = await setup();
    heldFields.add('a:parts.1.hue');
    const remote = sceneState({ devices: ['a_1', 'a_2', 'a_3'], active: ['a_1'] });
    remote.parts = [
      { hue: 99, saturation: 100, brightness: 50 },
      { hue: 150, saturation: 20, brightness: 80 },
    ];
    remote.revision = 2;
    applyState(stateMessage({ zones: { a: remote }, sequence: 2 }));
    expect(store.states!.a.parts[0].hue).toBe(10);
    expect(store.states!.a.parts[1].hue).toBe(150);
  });
});
