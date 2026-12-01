import { expect, it } from 'vitest';

import { lampList, litLamps } from '../../../src/core/lamps.ts';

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
