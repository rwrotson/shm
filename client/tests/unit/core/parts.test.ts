// src/core/parts.ts: part edit keys, their values in a scene and the PATCH body they become.
import { expect, it } from 'vitest';

import {
  fieldValue,
  parsePartKey,
  partKey,
  partValues,
  toPatch,
  withField,
} from '../../../src/core/parts.ts';
import { sceneState } from '../../support/state.ts';

it('names part fields by part number and parses them back', () => {
  expect(partKey(2, 'hue')).toBe('parts.2.hue');
  expect(parsePartKey('parts.3.velocity')).toEqual({ part: 3, field: 'velocity' });
  expect(parsePartKey('power')).toBeNull();
  expect(parsePartKey('parts.1.speed')).toBeNull();
});

it('reads and sets part values without touching the other parts', () => {
  const state = sceneState({ hue: 10 });
  state.parts.push({ hue: 20, saturation: 50, brightness: 5 });
  const changed = withField(state, 'parts.2.brightness', 90);
  expect(fieldValue(changed, 'parts.2.brightness')).toBe(90);
  expect(changed.parts[0]).toBe(state.parts[0]);
  expect(state.parts[1].brightness).toBe(5);
  expect(withField(state, 'parts.3.hue', 1)).toBe(state);
  expect(fieldValue(state, 'parts.3.hue')).toBeUndefined();
  expect(fieldValue(withField(state, 'power', false), 'power')).toBe(false);
  // A Zigbee part carries no effect or Velocity: the defaults fill them in.
  expect(partValues(state, 2)).toEqual({
    hue: 20,
    saturation: 50,
    brightness: 5,
    effect: null,
    velocity: 50,
  });
  expect(partValues(state, 9).hue).toBe(10);
});

it('turns part keys into the sparse parts map of the PATCH body', () => {
  expect(
    toPatch({
      power: true,
      'parts.1.hue': 3,
      'parts.2.effect': null,
      'parts.1.brightness': 4,
      active: ['a_1'],
    }),
  ).toEqual({
    power: true,
    active: ['a_1'],
    parts: { 1: { hue: 3, brightness: 4 }, 2: { effect: null } },
  });
  expect(toPatch({ power: false })).toEqual({ power: false });
});
