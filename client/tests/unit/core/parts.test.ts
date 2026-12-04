// src/core/parts.ts: part edit keys, their values in a scene and the PATCH body they become.
import { expect, it } from 'vitest';

import {
  entryPart,
  fieldValue,
  moveVertically,
  partNumbers,
  partOfDevice,
  cycleDevicePart,
  stepPart,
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

it('finds the part of a device and the scene numbers of a part', () => {
  const subscenes = [
    ['a', 'b', 'c'],
    ['d', 'e'],
  ];
  expect(partOfDevice(subscenes, 'a')).toBe(1);
  expect(partOfDevice(subscenes, 'e')).toBe(2);
  expect(partOfDevice(subscenes, 'unknown')).toBe(1);
  expect(partNumbers(['a', 'b', 'c', 'd', 'e'], ['d', 'e'])).toEqual([4, 5]);
  expect(partNumbers(['a', 'b', 'c', 'd', 'e'], ['a', 'c'])).toEqual([1, 3]);
});

it('steps through the columns of a row and enters the next scene at its nearest column', () => {
  expect(stepPart(1, 3, 1)).toBe(2);
  expect(stepPart(2, 3, 1)).toBe(3);
  expect(stepPart(3, 3, 1)).toBeNull();
  expect(stepPart(1, 3, -1)).toBeNull();
  expect(stepPart(3, 3, -1)).toBe(2);
  expect(stepPart(1, 1, 1)).toBeNull();
  // Moving right enters from the left edge, moving left from the right edge.
  expect(entryPart(3, 1)).toBe(1);
  expect(entryPart(3, -1)).toBe(3);
  expect(entryPart(1, -1)).toBe(1);
});

it('moves up and down through the rows of a card staying in the column', () => {
  // power, MASK, LAMP, HUE p1 p2, SAT p1 p2, BRI p1 p2, tabs (two controls here).
  const rows = [null, null, null, 'h', 'h', 's', 's', 'b', 'b', null, null];
  expect(moveVertically(rows, 3, 1)).toBe(5);
  expect(moveVertically(rows, 4, 1)).toBe(6);
  expect(moveVertically(rows, 6, -1)).toBe(4);
  expect(moveVertically(rows, 8, 1)).toBe(9);
  expect(moveVertically(rows, 3, -1)).toBe(2);
  expect(moveVertically(rows, 2, 1)).toBe(3);
  expect(moveVertically(rows, 0, -1)).toBeUndefined();
  expect(moveVertically(rows, 10, 1)).toBeUndefined();
  // A row with fewer columns takes its last one.
  expect(moveVertically([null, 'x', 'x', 'x', 'y'], 3, 1)).toBe(4);
  expect(moveVertically(['x', 'x', 'x', 'y'], 3, -1)).toBe(0);
});

const letters = ['a', 'b', 'c', 'd'];

it('cycleDevicePart opens part 2 from a single part', () => {
  expect(cycleDevicePart([letters], letters, 'b')).toEqual([['a', 'c', 'd'], ['b']]);
});

it('cycleDevicePart moves into an existing part keeping the scene order', () => {
  expect(
    cycleDevicePart(
      [
        ['a', 'c'],
        ['b', 'd'],
      ],
      letters,
      'a',
    ),
  ).toEqual([['c'], ['a', 'b', 'd']]);
});

it('cycleDevicePart opens a third part, wraps to part 1 and never makes a fourth', () => {
  const two = [
    ['a', 'b'],
    ['c', 'd'],
  ];
  const three = cycleDevicePart(two, letters, 'd');
  expect(three).toEqual([['a', 'b'], ['c'], ['d']]);
  expect(cycleDevicePart(three, letters, 'd')).toEqual([['a', 'b', 'd'], ['c']]);
});

it('cycleDevicePart compacts a part left empty', () => {
  expect(cycleDevicePart([['a'], ['b', 'c', 'd']], letters, 'a')).toEqual([letters]);
});

it('cycleDevicePart sends the only device of the last part back to part 1', () => {
  expect(cycleDevicePart([['a', 'b', 'c'], ['d']], letters, 'd')).toEqual([letters]);
  expect(cycleDevicePart([['a']], ['a'], 'a')).toEqual([['a']]);
});
