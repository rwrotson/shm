// src/core/color.ts: HSV to RGB, the same as the strip agent (server/src/app/devices/strip.py).
import { describe, expect, it } from 'vitest';

import { hsvToHex, hsvToRgb } from '../../../src/core/color.ts';
import { python } from '../../support/python.ts';

describe('colour', () => {
  it('converts HSV at full value to RGB and hex', () => {
    expect(hsvToRgb(0, 100), 'red').toEqual([255, 0, 0]);
    expect(hsvToRgb(120, 100), 'green').toEqual([0, 255, 0]);
    expect(hsvToRgb(240, 100), 'blue').toEqual([0, 0, 255]);
    expect(hsvToRgb(200, 0), 'no saturation is white').toEqual([255, 255, 255]);
    expect(hsvToRgb(-120, 100), 'hue wraps below 0').toEqual(hsvToRgb(240, 100));
    expect(hsvToRgb(480, 100), 'hue wraps above 360').toEqual(hsvToRgb(120, 100));
    expect(hsvToHex(30, 100), 'hex').toBe('#ff8000');
  });

  it('gives the same RGB as the strip agent (Python colorsys)', () => {
    const cases = [0, 17.5, 30, 59.9, 60, 90, 179, 180, 222.2, 300, 357.1875].flatMap((hue) =>
      [0, 33, 50, 100].map((saturation) => [hue, saturation] as const),
    );
    const expected = python<number[][]>(
      `import json; from app.devices.strip import rgb; print(json.dumps([rgb(h, s) for h, s in ${JSON.stringify(cases)}]))`,
    );
    cases.forEach(([hue, saturation], i) => {
      const actual = hsvToRgb(hue, saturation);
      const python = expected[i] ?? [];
      // Python rounds halves to even; one step apart is the only difference allowed.
      expect(
        actual.every((value, channel) => Math.abs(value - (python[channel] ?? NaN)) <= 1),
        `hsv ${String(hue)},${String(saturation)}: ${actual.join()} vs ${python.join()}`,
      ).toBe(true);
    });
  });
});
