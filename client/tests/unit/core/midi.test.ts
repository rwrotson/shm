// src/core/midi.ts: MIDI positions 0–127 and native units.
import { expect, it } from 'vitest';

import { fromMidi, MIDI_MAX, toMidi } from '../../../src/core/midi.ts';

it('maps MIDI positions to native units and back', () => {
  expect(fromMidi('hue', 127), 'hue 127 is not red again').toBe(357.1875);
  expect(fromMidi('brightness', MIDI_MAX), 'full brightness').toBe(100);
  expect(toMidi('saturation', 100), 'full saturation').toBe(MIDI_MAX);
  expect(toMidi('brightness', 150), 'clamped above').toBe(MIDI_MAX);
  expect(toMidi('velocity', -5), 'clamped below').toBe(0);
  for (const field of ['hue', 'saturation', 'brightness', 'velocity'] as const) {
    for (const position of [0, 1, 63.5, 100, 127]) {
      expect(
        Math.abs(toMidi(field, fromMidi(field, position)) - position),
        `${field} ${String(position)} round trip`,
      ).toBeLessThan(1e-9);
    }
  }
});
