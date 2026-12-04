import { describe, expect, it } from 'vitest';

import { sceneHex } from '../../../src/core/color.ts';
import { maskStops } from '../../../src/features/scenes/mask.ts';
import { sceneState } from '../../support/state.ts';

const part = (saturation: number) => ({
  hue: 0,
  saturation,
  brightness: 50,
  effect: null,
  velocity: 50,
});

describe('maskStops', () => {
  it('colours a lamp with only its own hue from its own part', () => {
    const state = sceneState({
      devices: ['l1', 'l2'],
      active: ['l1', 'l2'],
      parts: [part(100), part(30)],
      lamps: { l2: { hue: 200 } },
    });
    const stops = maskStops(state, [['l1'], ['l2']], 100, 'off', 'dim');
    expect(stops[0]).toMatch(/^var\(--scale-on\) /);
    expect(stops[1].startsWith(sceneHex(true, 200, 30))).toBe(true);
    expect(stops[1].startsWith(sceneHex(true, 200, 100))).toBe(false);
  });

  it('uses the off and disabled colours for unlit and disabled lamps', () => {
    const state = sceneState({ devices: ['l1', 'l2'], active: ['l1'], disabled: ['l1'] });
    const stops = maskStops(state, [['l1', 'l2']], 100, 'off', 'dim');
    expect(stops[0].startsWith('dim ')).toBe(true);
    expect(stops[1].startsWith('off ')).toBe(true);
  });
});
