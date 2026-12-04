// src/core/current.ts: the PSU current estimate against the server reference (server/src/shm/devices/strip.py).
import { expect, it } from 'vitest';

import { sceneCurrentMa, stripCurrentMa } from '../../../src/core/current.ts';
import type { Effect } from '../../../src/core/types.ts';
import { python } from '../../support/python.ts';

it('matches the server current estimate for every effect', () => {
  const effects: Effect[] = [null, 'solid', 'rainbow', 'pulse', 'chase'];
  const cases = effects.flatMap((effect) =>
    [0, 0.4, 3.3, 17].map((seconds) => ({
      power: true,
      hue: 200,
      saturation: 85,
      brightness: 70,
      effect,
      velocity: 40,
      seconds,
      count: 120,
    })),
  );
  const [first] = cases;
  if (!first) throw new Error('no cases');
  cases.push({ ...first, power: false });
  const expected = python<number[]>(
    'import json; from shm.devices.strip import StripValues, estimated_current_ma, render_strip; ' +
      `cases = json.loads(${JSON.stringify(JSON.stringify(cases))}); ` +
      "print(json.dumps([estimated_current_ma(render_strip(c['power'], StripValues(**{k: c[k] for k in ('hue', 'saturation', 'brightness', 'effect', 'velocity')}), c['seconds'], c['count'])) for c in cases]))",
  );
  cases.forEach((c, i) => {
    const actual = stripCurrentMa(c.power, c, c.count, c.seconds);
    // Black pixels still draw their idle current.
    const python = c.power ? (expected[i] ?? NaN) : c.count;
    const name = `${c.effect ?? 'null'} @${String(c.seconds)}s: ${String(actual)} vs ${String(python)}`;
    // Rounding of halves may differ by one step per channel.
    expect(Math.abs(actual - python), name).toBeLessThanOrEqual((c.count * 3 * 20) / 255);
    expect(Math.abs(actual - python), `${name} (over 1%)`).toBeLessThanOrEqual(
      Math.max(1, python * 0.01),
    );
  });
});

it('sums the strips of a scene, each with the values of its part', () => {
  const parts = [
    { hue: 0, saturation: 0, brightness: 100, effect: null, velocity: 50 },
    { hue: 120, saturation: 100, brightness: 20, effect: 'chase' as const, velocity: 90 },
  ];
  const strips = [
    { id: 'one', leds: 30 },
    { id: 'two', leds: 50 },
  ];
  const expected = python<number>(
    'import json; from shm.devices.strip import StripCommand, StripValues, estimated_current_ma, render; ' +
      `parts = json.loads(${JSON.stringify(JSON.stringify(parts))}); ` +
      "command = StripCommand(power=True, strips={'one': StripValues(**parts[0]), 'two': StripValues(**parts[1])}); " +
      "print(json.dumps(estimated_current_ma(render(command, 2.5, {'one': 30, 'two': 50}))))",
  );
  const actual = sceneCurrentMa(
    { power: true, parts },
    { strips, subscenes: [['one'], ['two']] },
    2.5,
  );
  expect(Math.abs(actual - expected)).toBeLessThanOrEqual(Math.max(1, expected * 0.01));
  // Without a split every strip takes part 1.
  expect(sceneCurrentMa({ power: true, parts }, { strips, subscenes: [['one', 'two']] }, 0)).toBe(
    stripCurrentMa(true, parts[0], 30, 0) + stripCurrentMa(true, parts[0], 50, 0),
  );
  expect(sceneCurrentMa({ power: false, parts }, { strips, subscenes: [] }, 0)).toBe(80);
});
