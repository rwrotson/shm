// MASK: the lamp fader of Zigbee scenes. Its scale is split into one zone per lamp at the gap
// ticks; the bars of lit lamps are accent, the others dark; the readout lists the lit lamps.
// M focuses the fader, Shift+arrows move it, Enter toggles the lamp under it, Space stays power.
import { assert, assertEquals } from '../support/assert.ts';
import { eachPanel } from '../support/fixtures.ts';
import type { Panel } from '../support/panel.ts';
import { type Box, distance, type Rgb } from '../support/pixels.ts';
import { SCALE_BAR_GAP, SCALE_BAR_SIZE, SCALE_PITCH, zoneSegments } from '../../src/core/scale.ts';

const VIEWPORTS = [1493, 1440, 1001, 390];
const SCALES = [1, 2];
type Mask = {
  zone: string;
  track: Box;
  devices: string[];
  active: string[];
  power: boolean;
  readout: string;
  accent: Rgb;
};

type PanelState = {
  zones: Record<string, { devices: string[]; active: string[]; power: boolean }>;
};

// Runs in the page.
async function measureMasks(): Promise<Mask[]> {
  const state = (await (await fetch('/api/state')).json()) as PanelState;
  const hex = (value: string) =>
    value
      .trim()
      .match(/[0-9a-f]{2}/gi)!
      .map((part) => parseInt(part, 16)) as Rgb;
  return [...document.querySelectorAll<HTMLElement>('.slider-mask')].map((row) => {
    const zone = row.closest<HTMLElement>('.scene-card')!.dataset.scene!;
    const rect = row.querySelector('.scale-track')!.getBoundingClientRect();
    return {
      zone,
      devices: state.zones[zone].devices,
      active: state.zones[zone].active,
      power: state.zones[zone].power,
      track: {
        top: rect.top + scrollY,
        bottom: rect.bottom + scrollY,
        left: rect.left + scrollX,
        right: rect.right + scrollX,
      },
      readout: row.querySelector('[data-value=mask]')!.textContent,
      accent: hex(getComputedStyle(document.documentElement).getPropertyValue('--accent')),
    };
  });
}

const OFF: Rgb = [0x43, 0x42, 0x3e];
// An off scene shows the on colours in greys: CSS grayscale() keeps their luminance.
const grey = (color: Rgb): Rgb => {
  const value = Math.round(0.2126 * color[0] + 0.7152 * color[1] + 0.0722 * color[2]);
  return [value, value, value];
};
// The on colour, or its grey while the scene is off (channels equal, luminance within 10).
const matches = (pixel: Rgb, color: Rgb, on: boolean) =>
  on
    ? distance(pixel, color) <= 8
    : Math.max(...pixel) - Math.min(...pixel) <= 6 && distance(pixel, grey(color)) <= 10;
const lamps = (mask: Pick<Mask, 'devices' | 'active'>) =>
  mask.devices.flatMap((device, i) => (mask.active.includes(device) ? [i + 1] : [])).join('·') ||
  'NONE';

// The Zigbee scenes of the served setup, in panel order: every one, and only these, has MASK.
const zigbeeScenes = async (page: Panel) =>
  (await page.setupConfig()).scenes.filter((scene) => scene.kind === 'zigbee');

async function checkMasks(page: Panel): Promise<void> {
  const masks = await page.call(measureMasks);
  assertEquals(
    masks.map((mask) => mask.zone),
    (await zigbeeScenes(page)).map((scene) => scene.id),
    'MASK rows',
  );
  const dpr = page.dpr;
  const height = await page.scrollHeight();
  const shot = await page.screenshot({ top: 0, left: 0, right: page.width, bottom: height });
  for (const mask of masks) {
    const name = `${page.width}px @${dpr}x ${mask.zone}`;
    assertEquals(mask.readout, lamps(mask), `${name}: readout`);
    const bars = (mask.track.right - mask.track.left + SCALE_BAR_GAP) / SCALE_PITCH;
    assert(Number.isInteger(bars), `${name}: track is not whole bars`);
    // Every bar of a lamp's zone has that lamp's colour; sample the middle pixel of each bar,
    // skipping the bar under the fader thumb.
    const thumb = await page.evaluate<number>(`(() => {
      const input = document.querySelector('.scene-card[data-scene="${mask.zone}"] input[data-field=mask]');
      return input.valueAsNumber;
    })()`);
    for (const [lamp, { start, end }] of zoneSegments(mask.devices.length, bars).entries()) {
      const lit = mask.active.includes(mask.devices[lamp]);
      for (let bar = start; bar < end; bar += SCALE_PITCH) {
        const x = mask.track.left + bar + SCALE_BAR_SIZE / 2;
        const thumbX = mask.track.left + (thumb / 127) * (mask.track.right - mask.track.left);
        if (Math.abs(x - thumbX) < 12) continue;
        const pixel = shot.rgb(shot.x(x), shot.y(mask.track.top + 4));
        assert(
          matches(pixel, lit ? mask.accent : OFF, mask.power),
          `${name}: lamp ${lamp + 1} bar at ${bar}px is ${pixel}, expected ${lit ? 'lit' : 'dark'}${mask.power ? '' : ' in greys (scene off)'}`,
        );
      }
    }
  }
}

type Fill = { zone: string; power: boolean; bar: Box; hue: Box; accent: Rgb };

// Runs in the page: the first bar of every SATURATION scale (filled whenever saturation > 0).
async function measureFills(): Promise<Fill[]> {
  const state = (await (await fetch('/api/state')).json()) as PanelState;
  const hex = (value: string) =>
    value
      .trim()
      .match(/[0-9a-f]{2}/gi)!
      .map((part) => parseInt(part, 16)) as Rgb;
  return [...document.querySelectorAll<HTMLElement>('.slider-saturation .scale-track')].map(
    (track) => {
      const zone = track.closest<HTMLElement>('.scene-card')!.dataset.scene!;
      const rect = track.getBoundingClientRect();
      const hue = track
        .closest<HTMLElement>('.scene-card')!
        .querySelector('.slider-hue .scale-track')!
        .getBoundingClientRect();
      return {
        hue: {
          top: hue.top + scrollY,
          bottom: hue.top + scrollY + 8,
          left: hue.left + scrollX,
          right: hue.left + scrollX + 8,
        },
        zone,
        power: state.zones[zone].power,
        accent: hex(getComputedStyle(document.documentElement).getPropertyValue('--accent')),
        bar: {
          top: rect.top + scrollY,
          bottom: rect.top + scrollY + 8,
          left: rect.left + scrollX,
          right: rect.left + scrollX + 8,
        },
      };
    },
  );
}

// Scale fills are accent while a scene is on and the same in greys while it is off, HUE included.
async function checkFills(page: Panel): Promise<void> {
  // PSU below 10 A: its first bar (filled by any current) is the grey of the accent; OVER shows the accent.
  const psu = await page.evaluate<{
    left: number;
    top: number;
    over: boolean;
    accent: Rgb;
  }>(`(() => {
    const rect = document.querySelector(".psu-track").getBoundingClientRect();
    const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim().match(/[0-9a-f]{2}/gi).map(part => parseInt(part, 16));
    return { left: rect.left + scrollX, top: rect.top + scrollY, over: document.querySelector("#psu").classList.contains("is-over"), accent };
  })()`);
  const fills = await page.call(measureFills);
  assertEquals(fills.length, 5, 'SATURATION scales');
  const height = await page.scrollHeight();
  const shot = await page.screenshot({ top: 0, left: 0, right: page.width, bottom: height });
  const psuPixel = shot.rgb(shot.x(psu.left + 4), shot.y(psu.top + 4));
  assert(
    matches(psuPixel, psu.accent, psu.over),
    `${page.width}px @${page.dpr}x: PSU fill ${psuPixel}, expected ${psu.over ? 'accent (over)' : 'grey of the accent'}`,
  );
  for (const fill of fills) {
    const pixel = shot.rgb(shot.x(fill.bar.left + 4), shot.y(fill.bar.top + 4));
    assert(
      matches(pixel, fill.accent, fill.power),
      `${page.width}px @${page.dpr}x ${fill.zone}: saturation fill ${pixel}, expected ${fill.power ? 'accent (on)' : 'grey of the accent (off)'}`,
    );
    // HUE: the rainbow while on (first stop #d76d64), the same rainbow in greys while off.
    const hue = shot.rgb(shot.x(fill.hue.left + 4), shot.y(fill.hue.top + 4));
    const spread = Math.max(...hue) - Math.min(...hue);
    assert(
      fill.power ? spread > 60 : spread <= 6,
      `${page.width}px @${page.dpr}x ${fill.zone}: hue bar ${hue} should be ${fill.power ? 'coloured (on)' : 'grey (off)'}`,
    );
  }
}

const focused = (page: Panel) =>
  page.evaluate<string>(
    `(() => { const e = document.activeElement; return e.closest(".scene-card")?.dataset.scene + ":" + e.dataset.field; })()`,
  );
const readoutOf = (page: Panel, zone: string) =>
  page.evaluate<string>(
    `document.querySelector('.scene-card[data-scene="${zone}"] [data-value=mask]').textContent`,
  );

async function checkKeyboard(page: Panel): Promise<void> {
  // With no scene selected, M goes to the first Zigbee scene (lamps 1·3·4 lit by the harness).
  const { id, devices: lamp } = (await zigbeeScenes(page))[0];
  const readout = (page: Panel) => readoutOf(page, id);
  const before = page.patches.length;
  await page.evaluate(`document.activeElement?.blur?.()`);
  await page.press('m');
  assertEquals(await focused(page), `${id}:mask`, "M focuses the first Zigbee scene's MASK");
  assertEquals(await readout(page), '1·3·4', 'initial lamps');

  // The fader starts in lamp 1's zone: Enter turns lamp 1 off.
  await page.press('Enter');
  await page.waitForPatches(before + 1);
  assertEquals(
    page.patches.at(-1),
    { zone: id, patch: { active: [lamp[2], lamp[3]] } },
    'Enter on lamp 1',
  );
  assertEquals(await readout(page), '3·4', 'lamp 1 off');

  // Shift+Right moves the fader into lamp 2's zone (positions 26…), Enter turns lamp 2 on.
  for (let i = 0; i < 14; i++) await page.press('Shift+ArrowRight');
  await page.press('Enter');
  await page.waitForPatches(before + 2);
  assertEquals(
    page.patches.at(-1)!.patch,
    { active: [lamp[1], lamp[2], lamp[3]] },
    'Enter on lamp 2',
  );
  assertEquals(await readout(page), '2·3·4', 'lamp 2 on');

  // Space is still scene power, not a lamp; the fills turn from white to accent and back.
  await page.press('Space');
  await page.waitForPatches(before + 3);
  assertEquals(Object.keys(page.patches.at(-1)!.patch), ['power'], 'Space toggles power');
  await checkMasks(page);
  await checkFills(page);
  await page.press('Space');
  await page.waitForPatches(before + 4);
  await checkMasks(page);
  await checkFills(page);

  // Restore lamps 1·3·4 for the next steps.
  await page.press('Enter');
  await page.waitForPatches(before + 5);
  for (let i = 0; i < 14; i++) await page.press('Shift+ArrowLeft');
  await page.press('Enter');
  await page.waitForPatches(before + 6);
  assertEquals(await readout(page), '1·3·4', 'restored');
  await page.evaluate(`document.activeElement?.blur?.()`);
}

eachPanel(
  'MASK: one zone per lamp, lit zones in accent, Enter toggles the lamp under the fader',
  VIEWPORTS,
  SCALES,
  async (page) => {
    await checkMasks(page);
    await checkFills(page);
    await checkKeyboard(page);
    await checkMasks(page);
  },
);
