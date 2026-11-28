// src/core/current.ts: the PSU current estimate against the strip agent's own (server/src/app/devices/strip.py).
import { expect, it } from 'vitest';

import { stripCurrentMa } from '../../../src/core/current.ts';
import type { Effect, SceneState } from '../../../src/core/types.ts';
import { python } from '../../support/python.ts';

it("estimates the strip agent's current for every effect", () => {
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
    'import json; from app.devices.strip import StripCommand, estimated_current_ma, render; ' +
      `cases = json.loads(${JSON.stringify(JSON.stringify(cases))}); ` +
      "print(json.dumps([estimated_current_ma(render(StripCommand(**{k: c[k] for k in ('power', 'hue', 'saturation', 'brightness', 'effect', 'velocity')}), c['seconds'], c['count'])) for c in cases]))",
  );
  cases.forEach((c, i) => {
    const state = { ...c } as unknown as SceneState;
    const actual = stripCurrentMa(state, c.count, c.seconds);
    // Off: the agent sends black pixels, which still draw their idle current.
    const python = c.power ? (expected[i] ?? NaN) : c.count;
    const name = `${c.effect ?? 'null'} @${String(c.seconds)}s: ${String(actual)} vs ${String(python)}`;
    // Rounding of halves may differ by one step per channel.
    expect(Math.abs(actual - python), name).toBeLessThanOrEqual((c.count * 3 * 20) / 255);
    expect(Math.abs(actual - python), `${name} (over 1%)`).toBeLessThanOrEqual(
      Math.max(1, python * 0.01),
    );
  });
});
