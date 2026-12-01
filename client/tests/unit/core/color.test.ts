// src/core/color.ts: HSV to RGB, compared with the server reference (server/src/shm/devices/strip.py).
import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import {
  COOLEST_MIRED,
  hsvToHex,
  hsvToRgb,
  isWhite,
  kelvinToRgb,
  sceneHex,
  WARMEST_MIRED,
  whiteMired,
} from '../../../src/core/color.ts';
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

  it('gives the same RGB as the server (Python colorsys)', () => {
    const cases = [0, 17.5, 30, 59.9, 60, 90, 179, 180, 222.2, 300, 357.1875].flatMap((hue) =>
      [0, 33, 50, 100].map((saturation) => [hue, saturation] as const),
    );
    const expected = python<number[][]>(
      `import json; from shm.devices.strip import rgb; print(json.dumps([rgb(h, s) for h, s in ${JSON.stringify(cases)}]))`,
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

  it('shows a Zigbee scene at saturation 0 as white of the colour temperature its hue selects', () => {
    const top = (127 * 360) / 128;
    expect(isWhite(true, 0)).toBe(true);
    expect(isWhite(true, 0.5), 'any saturation is colour').toBe(false);
    expect(isWhite(false, 0), 'strips have no white LEDs').toBe(false);
    expect(whiteMired(0)).toBe(WARMEST_MIRED);
    expect(whiteMired(top)).toBe(COOLEST_MIRED);
    expect(whiteMired(-10)).toBe(WARMEST_MIRED);
    expect(sceneHex(true, 0, 0)).toBe('#ff890e');
    expect(sceneHex(true, top, 0)).toBe('#fffffb');
    expect(sceneHex(false, 30, 0), 'a strip at saturation 0 is plain white').toBe('#ffffff');
    expect(sceneHex(true, 30, 100)).toBe(hsvToHex(30, 100));
  });

  it('maps hue to the same colour temperature as the server', () => {
    const hues = [0, 45, 90, 178.6, 270, 357.1875];
    const expected = python<number[]>(
      `import json; from shm.devices.adapters import color_temp; print(json.dumps([color_temp(h) for h in ${JSON.stringify(hues)}]))`,
    );
    expect(hues.map(whiteMired)).toEqual(expected);
  });

  it('draws the white HUE scale with the warmest, middle and coolest white', () => {
    const css = readFileSync(new URL('../../../src/ui/slider.css', import.meta.url), 'utf8');
    const stops = [WARMEST_MIRED, 326, COOLEST_MIRED]
      .map(
        (mired) =>
          `#${kelvinToRgb(1e6 / mired)
            .map((v) => v.toString(16).padStart(2, '0'))
            .join('')}`,
      )
      .join(', ');
    expect(css).toContain(
      `.is-white .slider-hue .scale-track {\n  background: linear-gradient(to right, ${stops});`,
    );
  });
});
