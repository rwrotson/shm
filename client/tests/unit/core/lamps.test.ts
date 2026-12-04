import { expect, it } from 'vitest';

import {
  hasOwnValues,
  lampList,
  lampValues,
  litLamps,
  withLampField,
  withoutLamp,
} from '../../../src/core/lamps.ts';

it('lists active, enabled lamps by their position in the scene', () => {
  const numbers = litLamps({
    devices: ['a', 'b', 'c', 'd'],
    active: ['d', 'c', 'a'],
    disabled: ['c'],
  });
  expect(numbers).toEqual([1, 4]);
  expect(lampList(numbers)).toBe('1·4');
  expect(lampList([])).toBe('NONE');
});

it("takes a lamp's own values where set and the scene's otherwise", () => {
  const state = {
    parts: [
      { hue: 30, saturation: 100, brightness: 60 },
      { hue: 5, saturation: 6, brightness: 7 },
    ],
    lamps: { b: { hue: 200 } },
  };
  expect(lampValues(state, 'b')).toEqual({ hue: 200, saturation: 100, brightness: 60 });
  expect(lampValues(state, 'a')).toEqual({ hue: 30, saturation: 100, brightness: 60 });
  expect(lampValues(state, 'b', 2)).toEqual({ hue: 200, saturation: 6, brightness: 7 });
  expect(hasOwnValues(state.lamps, 'b')).toBe(true);
  expect(hasOwnValues({ a: {} }, 'a')).toBe(false);
  expect(hasOwnValues(state.lamps, 'a')).toBe(false);
});

it('builds whole lamp maps without changing the given one', () => {
  const lamps = { a: { hue: 10 } };
  expect(withLampField(lamps, 'a', 'brightness', 5)).toEqual({ a: { hue: 10, brightness: 5 } });
  expect(withLampField(lamps, 'b', 'saturation', 0)).toEqual({
    a: { hue: 10 },
    b: { saturation: 0 },
  });
  expect(withoutLamp(lamps, 'a')).toEqual({});
  expect(lamps).toEqual({ a: { hue: 10 } });
});
