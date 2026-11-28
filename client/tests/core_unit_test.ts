// Unit tests for web/core/ and the zone fader, without a browser: colour, MIDI positions, effect zones,
// and the PSU current estimate against the strip agent's own (server/src/app/devices/strip.py).
import { assert, assertEquals } from "./assert.ts";
import { PYTHON, ROOT } from "./browser.ts";
import { hsvToHex, hsvToRgb } from "../src/core/color.ts";
import { stripCurrentMa } from "../src/core/current.ts";
import { effectGlyphs, effectName, effectOptions } from "../src/core/effects.ts";
import { fromMidi, MIDI_MAX, toMidi } from "../src/core/midi.ts";
import type { Effect, SceneState } from "../src/core/types.ts";
import { zoneFaderPosition, zoneOf } from "../src/ui/zone-fader.ts";

async function python<T>(script: string): Promise<T> {
  const output = await new Deno.Command(PYTHON, { args: ["-c", script], cwd: ROOT, stdout: "piped", stderr: "piped" }).output();
  assert(output.success, `${PYTHON} failed: ${new TextDecoder().decode(output.stderr)}`);
  return JSON.parse(new TextDecoder().decode(output.stdout));
}

Deno.test("colour: HSV at full value to RGB and hex", () => {
  assertEquals(hsvToRgb(0, 100), [255, 0, 0], "red");
  assertEquals(hsvToRgb(120, 100), [0, 255, 0], "green");
  assertEquals(hsvToRgb(240, 100), [0, 0, 255], "blue");
  assertEquals(hsvToRgb(200, 0), [255, 255, 255], "no saturation is white");
  assertEquals(hsvToRgb(-120, 100), hsvToRgb(240, 100), "hue wraps below 0");
  assertEquals(hsvToRgb(480, 100), hsvToRgb(120, 100), "hue wraps above 360");
  assertEquals(hsvToHex(30, 100), "#ff8000", "hex");
});

Deno.test("colour: the same RGB as the strip agent (Python colorsys)", async () => {
  const cases = [0, 17.5, 30, 59.9, 60, 90, 179, 180, 222.2, 300, 357.1875].flatMap((hue) => [0, 33, 50, 100].map((saturation) => [hue, saturation]));
  const expected = await python<number[][]>(
    `import json; from app.devices.strip import rgb; print(json.dumps([rgb(h, s) for h, s in ${JSON.stringify(cases)}]))`,
  );
  cases.forEach(([hue, saturation], i) => {
    const actual = hsvToRgb(hue, saturation);
    // Python rounds halves to even; one step apart is the only difference allowed.
    assert(actual.every((value, channel) => Math.abs(value - expected[i][channel]) <= 1), `hsv ${hue},${saturation}: ${actual} vs ${expected[i]}`);
  });
});

Deno.test("MIDI positions: native units and back", () => {
  assertEquals(fromMidi("hue", 127), 357.1875, "hue 127 is not red again");
  assertEquals(fromMidi("brightness", MIDI_MAX), 100, "full brightness");
  assertEquals(toMidi("saturation", 100), MIDI_MAX, "full saturation");
  assertEquals(toMidi("brightness", 150), MIDI_MAX, "clamped above");
  assertEquals(toMidi("velocity", -5), 0, "clamped below");
  for (const field of ["hue", "saturation", "brightness", "velocity"] as const) {
    for (const position of [0, 1, 63.5, 100, 127]) {
      assert(Math.abs(toMidi(field, fromMidi(field, position)) - position) < 1e-9, `${field} ${position} round trip`);
    }
  }
});

Deno.test("effects: five equal zones, NULL first, a glyph per effect", () => {
  assertEquals(effectOptions[0], null, "NULL first");
  assertEquals(effectOptions.map(effectName), ["NULL", "SOLID", "RAINBOW", "PULSE", "CHASE"], "names");
  for (const effect of effectOptions) if (effect) assert(effectGlyphs[effect], `${effect} glyph`);
  // The zones of STYLES.md: 0–25, 26–51, 52–76, 77–102, 103–127.
  const firsts = [0, 26, 52, 77, 103];
  firsts.forEach((first, i) => {
    assertEquals(zoneOf(first, effectOptions.length), i, `zone ${i} starts at ${first}`);
    if (i > 0) assertEquals(zoneOf(first - 1, effectOptions.length), i - 1, `zone ${i - 1} ends at ${first - 1}`);
  });
});

Deno.test("zone fader: keeps its position inside the value's zone, else the zone centre", () => {
  const count = effectOptions.length;
  assertEquals(zoneFaderPosition(undefined, 2, count), 64, "no position: the centre");
  assertEquals(zoneFaderPosition(55, 2, count), 55, "a position in the zone is kept");
  assertEquals(zoneFaderPosition(10, 2, count), 64, "a position in another zone moves to the centre");
  for (let index = 0; index < count; index++) assertEquals(zoneOf(zoneFaderPosition(undefined, index, count), count), index, `centre of ${index}`);
});

Deno.test("PSU estimate: the strip agent's current for every effect", async () => {
  const effects: Effect[] = [null, "solid", "rainbow", "pulse", "chase"];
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
    }))
  );
  cases.push({ ...cases[0], power: false });
  const expected = await python<number[]>(
    "import json; from app.devices.strip import StripCommand, estimated_current_ma, render; " +
      `cases = json.loads(${JSON.stringify(JSON.stringify(cases))}); ` +
      "print(json.dumps([estimated_current_ma(render(StripCommand(**{k: c[k] for k in ('power', 'hue', 'saturation', 'brightness', 'effect', 'velocity')}), c['seconds'], c['count'])) for c in cases]))",
  );
  cases.forEach((c, i) => {
    const state = { ...c } as unknown as SceneState;
    const actual = stripCurrentMa(state, c.count, c.seconds);
    // Off: the agent sends black pixels, which still draw their idle current.
    const python = c.power ? expected[i] : c.count;
    // Rounding of halves may differ by one step per channel.
    assert(Math.abs(actual - python) <= c.count * 3 * 20 / 255, `${c.effect ?? "null"} @${c.seconds}s: ${actual} vs ${python}`);
    assert(Math.abs(actual - python) <= Math.max(1, python * 0.01), `${c.effect ?? "null"} @${c.seconds}s: ${actual} vs ${python} (over 1%)`);
  });
});
