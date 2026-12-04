// src/core/scale.ts: zone boundaries and gap-centred ticks for any number of zones.
import { readFileSync } from 'node:fs';

import { expect, it } from 'vitest';

import {
  gapTickLefts,
  PART_GAP_MIN,
  PART_MIN_BARS,
  partColumns,
  SCALE_BAR_GAP,
  SCALE_BAR_SIZE,
  SCALE_PITCH,
  trackWidth,
  zoneBoundaries,
  zoneCenter,
  zoneIndexAt,
  zoneSegments,
} from '../../../src/core/scale.ts';

const MAX = 127;
const at = <T>(values: readonly T[], index: number): T => {
  const value = values[index];
  if (value === undefined) throw new Error(`no item ${String(index)}`);
  return value;
};

it('puts zone boundaries at the first position of each next zone', () => {
  for (let count = 2; count <= 30; count++) {
    const boundaries = zoneBoundaries(count, MAX);
    const name = `${String(count)} zones`;
    expect(boundaries.length, name).toBe(count - 1);
    boundaries.forEach((boundary, i) => {
      expect(zoneIndexAt(boundary, count, MAX), `${name}: boundary ${String(boundary)}`).toBe(
        i + 1,
      );
      expect(
        zoneIndexAt(boundary - 1, count, MAX),
        `${name}: before boundary ${String(boundary)}`,
      ).toBe(i);
    });
    expect([zoneIndexAt(0, count, MAX), zoneIndexAt(MAX, count, MAX)], `${name}: ends`).toEqual([
      0,
      count - 1,
    ]);
  }
});

it('sets zone ticks in the middle pixel of distinct gaps, in order, near their boundary', () => {
  for (let count = 2; count <= 30; count++) {
    const boundaries = zoneBoundaries(count, MAX);
    for (let bars = count; bars <= 80; bars++) {
      const lefts = gapTickLefts(boundaries, bars, MAX);
      const name = `${String(count)} zones on ${String(bars)} bars`;
      expect(lefts.length, name).toBe(boundaries.length);
      lefts.forEach((left, i) => {
        // Gap k spans [k·pitch − 3, k·pitch); its middle pixel is k·pitch − 2.
        const gap = (left + SCALE_BAR_GAP - 1) / SCALE_PITCH;
        expect(
          Number.isInteger(gap) && gap >= 1 && gap <= bars - 1,
          `${name}: tick ${String(i)} at ${String(left)}px is not in a gap middle`,
        ).toBe(true);
        if (i > 0) {
          expect(
            left > at(lefts, i - 1),
            `${name}: ticks ${String(i - 1)} and ${String(i)} share a gap or are out of order`,
          ).toBe(true);
        }
      });
      // With room to spare, every tick is the nearest gap to its boundary on the fill.
      if (bars >= 3 * count) {
        lefts.forEach((left, i) => {
          const exact = (at(boundaries, i) / MAX) * trackWidth(bars);
          expect(
            Math.abs(left + 0.5 - exact),
            `${name}: tick ${String(i)} at ${String(left)}px is far from ${exact.toFixed(1)}px`,
          ).toBeLessThanOrEqual(SCALE_PITCH / 2 + 1);
        });
      }
    }
  }
});

it('rejects too many zones for the scale', () => {
  expect(() => gapTickLefts(zoneBoundaries(10, MAX), 9, MAX)).toThrow(
    new Error('9 zone ticks need 9 gaps; a 9-bar scale has 8'),
  );
});

it('puts zone centres inside their zones', () => {
  for (let count = 1; count <= 30; count++) {
    for (let i = 0; i < count; i++) {
      expect(
        zoneIndexAt(zoneCenter(i, count, MAX), count, MAX),
        `${String(count)} zones: centre of ${String(i)}`,
      ).toBe(i);
    }
  }
});

it('tiles the track with zone segments bar by bar, split at the gap ticks', () => {
  for (let count = 1; count <= 12; count++) {
    for (let bars = count; bars <= 80; bars++) {
      const name = `${String(count)} zones on ${String(bars)} bars`;
      const segments = zoneSegments(count, bars, MAX);
      const ticks = gapTickLefts(zoneBoundaries(count, MAX), bars, MAX);
      expect(segments.length, name).toBe(count);
      expect([at(segments, 0).start, at(segments, count - 1).end], `${name}: ends`).toEqual([
        0,
        trackWidth(bars),
      ]);
      segments.forEach(({ start, end }, i) => {
        expect(
          start % SCALE_PITCH === 0 && (end + SCALE_BAR_GAP) % SCALE_PITCH === 0,
          `${name}: zone ${String(i)} [${String(start)}, ${String(end)}) is not whole bars`,
        ).toBe(true);
        expect(end - start, `${name}: zone ${String(i)} has no bar`).toBeGreaterThanOrEqual(
          SCALE_BAR_SIZE,
        );
        if (i > 0) {
          // The gap between two zones is exactly the gap holding their tick.
          const tick = at(ticks, i - 1);
          expect([at(segments, i - 1).end, start], `${name}: split ${String(i)}`).toEqual([
            tick - 1,
            tick + 2,
          ]);
        }
      });
    }
  }
});

it('matches the CSS bar tokens to the scale geometry', () => {
  const tokens = readFileSync(new URL('../../../src/styles/tokens.css', import.meta.url), 'utf8');
  const px = (name: string) => Number(new RegExp(`--${name}: (\\d+)px;`).exec(tokens)?.[1]);
  expect(px('bar'), '--bar').toBe(SCALE_BAR_SIZE);
  expect(px('bar-gap'), '--bar-gap').toBe(SCALE_BAR_GAP);
});

it('lays CTRL columns out in whole bars with equal whole-pixel gaps, and keeps room for effect ticks', () => {
  // Card content widths: 268 at 320, 1493 and 621 px viewports, 308 at 360, 323 at 375, 568 at 620, 678 at 1440.
  for (const width of [268, 269, 291, 308, 323, 568, 678, 1000]) {
    for (const count of [2, 3]) {
      const { bars, gap } = partColumns(width, count);
      expect(Number.isInteger(gap), `${width}/${count}`).toBe(true);
      expect(gap).toBeGreaterThanOrEqual(PART_GAP_MIN);
      // Five effects need four gaps, so five bars.
      expect(bars).toBeGreaterThanOrEqual(PART_MIN_BARS);
      expect(() => gapTickLefts(zoneBoundaries(5), bars)).not.toThrow();
      // The columns and gaps fit the width, and one more bar would not.
      expect(count * trackWidth(bars) + (count - 1) * gap).toBeLessThanOrEqual(width);
      expect(count * trackWidth(bars + 1) + (count - 1) * PART_GAP_MIN).toBeGreaterThan(width);
    }
  }
  // The narrowest supported card: three columns of 8 bars (85 px) with 6 px gaps.
  expect(partColumns(268, 3)).toEqual({ bars: 8, gap: 6 });
  expect(partColumns(268, 2)).toEqual({ bars: 12, gap: 10 });
  expect(partColumns(100, 3).bars).toBe(PART_MIN_BARS);
});
