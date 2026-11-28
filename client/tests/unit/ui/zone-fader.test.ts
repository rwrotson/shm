// src/ui/zone-fader.ts: the fader position of a zone value.
import { expect, it } from 'vitest';

import { effectOptions } from '../../../src/core/effects.ts';
import { zoneFaderPosition, zoneOf } from '../../../src/ui/zone-fader.ts';

it("keeps its position inside the value's zone, else the zone centre", () => {
  const count = effectOptions.length;
  expect(zoneFaderPosition(undefined, 2, count), 'no position: the centre').toBe(64);
  expect(zoneFaderPosition(55, 2, count), 'a position in the zone is kept').toBe(55);
  expect(zoneFaderPosition(10, 2, count), 'a position in another zone moves to the centre').toBe(
    64,
  );
  for (let index = 0; index < count; index++) {
    expect(
      zoneOf(zoneFaderPosition(undefined, index, count), count),
      `centre of ${String(index)}`,
    ).toBe(index);
  }
});
