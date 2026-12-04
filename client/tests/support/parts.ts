// The fixture setup with subscenes: the panel state of the abstract test setup (server/tests/fixtures/setup.toml)
// with three scenes split into parts, the others left whole to compare with.
//   strip_a (one strip, one part)       zigbee_a: 5 lamps in 2 parts (1·2·3, 4·5)
//   strip_b (two strips, 2 parts)       zigbee_b: 3 lamps in 3 parts (1, 2, 3)
//   zigbee_c: 3 lamps, one part
import type { PartState } from '../../src/core/types.ts';
import type { Initial } from './fake-api.ts';

const PARTS: Record<string, string[][]> = {
  strip_b: [['strip_b_1'], ['strip_b_2']],
  zigbee_a: [
    ['zigbee_a_1', 'zigbee_a_2', 'zigbee_a_3'],
    ['zigbee_a_4', 'zigbee_a_5'],
  ],
  zigbee_b: [['zigbee_b_1'], ['zigbee_b_2'], ['zigbee_b_3']],
};

// Distinct values per part, so a column showing another part's value is noticed.
const VALUES: Record<string, PartState[]> = {
  strip_b: [
    { hue: 30, saturation: 100, brightness: 60, effect: 'rainbow', velocity: 20 },
    { hue: 300, saturation: 70, brightness: 40, effect: 'pulse', velocity: 90 },
  ],
  zigbee_a: [
    { hue: 10, saturation: 100, brightness: 50 },
    { hue: 200, saturation: 40, brightness: 90 },
  ],
  zigbee_b: [
    { hue: 0, saturation: 100, brightness: 30 },
    { hue: 120, saturation: 100, brightness: 60 },
    { hue: 240, saturation: 0, brightness: 100 },
  ],
};

export function withParts(initial: Initial): Initial {
  for (const scene of initial.config.scenes) {
    const parts = PARTS[scene.id];
    if (parts) scene.subscenes = parts;
  }
  for (const [id, values] of Object.entries(VALUES)) {
    const zone = initial.state.zones[id];
    zone.parts = values;
    zone.power = true;
  }
  return initial;
}
