// src/core/effects.ts: the effect list and its fader zones.
import { expect, it } from 'vitest';

import { effectGlyphs, effectName, effectOptions } from '../../../src/core/effects.ts';
import { zoneOf } from '../../../src/ui/zone-fader.ts';

it('has five equal zones, NULL first, a glyph per effect', () => {
  expect(effectOptions[0], 'NULL first').toBeNull();
  expect(effectOptions.map(effectName), 'names').toEqual([
    'NULL',
    'SOLID',
    'RAINBOW',
    'PULSE',
    'CHASE',
  ]);
  for (const effect of effectOptions) if (effect) expect(effectGlyphs[effect], effect).toBeTruthy();
  // The zones of STYLES.md: 0–25, 26–51, 52–76, 77–102, 103–127.
  const firsts = [0, 26, 52, 77, 103];
  firsts.forEach((first, i) => {
    expect(
      zoneOf(first, effectOptions.length),
      `zone ${String(i)} starts at ${String(first)}`,
    ).toBe(i);
    if (i > 0) {
      expect(
        zoneOf(first - 1, effectOptions.length),
        `zone ${String(i - 1)} ends at ${String(first - 1)}`,
      ).toBe(i - 1);
    }
  });
});
