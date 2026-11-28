// Pixel test for scale ticks: every effect and MASK zone tick and PSU tick (8 A, 10 A) is a 1px line in the
// middle pixel of a 3px gap between bars, one effect tick per zone boundary (whatever the number of
// effects). All ticks look alike: 5px tall, upward only, ending 2px above the bars.
import { assert, assertEquals } from '../support/assert.ts';
import { eachPanel } from '../support/fixtures.ts';
import type { Panel } from '../support/panel.ts';
import { type Box, distance, type Rgb } from '../support/pixels.ts';
import {
  SCALE_BAR_GAP,
  SCALE_BAR_SIZE,
  SCALE_PITCH,
  zoneBoundaries,
} from '../../src/core/scale.ts';

const VIEWPORTS = [1493, 1440, 1001, 390];
const SCALES = [1, 2];
type Scale = {
  scene: string;
  track: Box;
  ticks: Box[];
  boundaries: number[];
  tick: Rgb;
  background: Rgb;
};
const PSU = 'psu';

// Runs in the page.
function measureScales(): Scale[] {
  const background = (element: Element) => {
    for (let node: Element | null = element; node; node = node.parentElement) {
      const color = getComputedStyle(node).backgroundColor;
      if (color !== 'rgba(0, 0, 0, 0)') return pageRgb(color);
    }
    return pageRgb(getComputedStyle(document.body).backgroundColor);
  };
  const scale = (scene: string, track: Element, ticks: HTMLElement[]) => ({
    scene,
    track: pageBox(track),
    ticks: ticks.map((tick) => pageBox(tick)),
    boundaries: ticks.map((tick) => Number(tick.dataset.boundary)),
    tick: pageRgb(getComputedStyle(ticks[0]).backgroundColor),
    background: background(track.parentElement!),
  });
  const psu = document.querySelector('.psu-meter')!;
  return [
    ...[...document.querySelectorAll<HTMLElement>('.slider-effect, .slider-mask')].map((row) =>
      scale(
        `${row.closest<HTMLElement>('.scene-card')!.dataset.scene!} ${row.classList.contains('slider-mask') ? 'mask' : 'effect'}`,
        row.querySelector('.scale-track')!,
        [...row.querySelectorAll<HTMLElement>('.zone-tick')],
      ),
    ),
    scale('psu', psu.querySelector('.psu-track')!, [
      ...psu.querySelectorAll<HTMLElement>('.psu-tick'),
    ]),
  ];
}

async function checkTicks(page: Panel): Promise<void> {
  const scales = await page.call(measureScales);
  assertEquals(scales.length, 6, 'two effect scales, three MASK scales and the PSU meter');
  const dpr = page.dpr;
  const height = await page.scrollHeight();
  const shot = await page.screenshot({ top: 0, left: 0, right: page.width, bottom: height });

  for (const scale of scales) {
    const name = `${page.width}px @${dpr}x ${scale.scene}`;
    const { track } = scale;
    assert(
      [track.left, track.right, track.top, track.bottom].every(Number.isInteger),
      `${name}: track edges ${JSON.stringify(track)} are not whole pixels`,
    );
    const bars = (track.right - track.left + SCALE_BAR_GAP) / SCALE_PITCH;
    assert(Number.isInteger(bars), `${name}: track is not a whole number of bars`);
    // One tick per boundary between consecutive equal effect zones; PSU: the 8 A limiter and the 10 A supply.
    assertEquals(
      scale.boundaries,
      scale.scene === PSU ? [8000, 10000] : zoneBoundaries(scale.boundaries.length + 1),
      `${name}: tick boundaries`,
    );

    let previous = -1;
    for (const [i, tick] of scale.ticks.entries()) {
      const left = tick.left - track.left;
      assertEquals(tick.right - tick.left, 1, `${name}: tick ${i} width`);
      const gap = (left + SCALE_BAR_GAP - 1) / SCALE_PITCH;
      assert(
        Number.isInteger(gap) && gap >= 1 && gap <= bars - 1,
        `${name}: tick ${i} at ${left}px is not in the middle of a gap`,
      );
      assert(
        gap > previous,
        `${name}: tick ${i} shares a gap with the previous one or is out of order`,
      );
      previous = gap;

      assertEquals(
        [tick.bottom - tick.top, track.top - tick.bottom],
        [5, 2],
        `${name}: tick ${i} height and gap above the bars`,
      );

      // Pixels: on the bar rows the tick column and ±1px are the gap, ±2px are bars; the tick itself is drawn.
      const x = shot.x(tick.left);
      for (let y = shot.y(track.top); y < shot.y(track.bottom); y++) {
        for (let dx = -1; dx <= 1; dx++) {
          for (let sub = 0; sub < dpr; sub++) {
            const pixel = shot.rgb(x + dx * dpr + sub, y);
            assert(
              distance(pixel, scale.background) <= 8,
              `${name}: tick ${i} column ${dx} is not over a gap (${pixel})`,
            );
          }
        }
        for (const dx of [-2, 2]) {
          const pixel = shot.rgb(x + dx * dpr + (dx < 0 ? dpr - 1 : 0), y);
          assert(
            distance(pixel, scale.background) > 8,
            `${name}: tick ${i} column ${dx} should be a bar (${pixel})`,
          );
        }
      }
      const tickPixel = shot.rgb(x, shot.y(tick.top));
      assert(
        distance(tickPixel, scale.tick) <= 8,
        `${name}: tick ${i} is not drawn (${tickPixel})`,
      );
    }
  }
}

eachPanel(
  'scale ticks (effect zones, PSU) in the middle of the gaps between bars',
  VIEWPORTS,
  SCALES,
  checkTicks,
);

type Placeholder = { row: Box; width: number; track: number; line: Rgb; background: Rgb };

// Runs in the page.
function measurePlaceholders(): Placeholder[] {
  return [...document.querySelectorAll<HTMLElement>('.control-placeholder')].map((row) => {
    const rect = row.getBoundingClientRect();
    const before = getComputedStyle(row, '::before');
    return {
      row: {
        top: rect.top + scrollY,
        bottom: rect.bottom + scrollY,
        left: rect.left + scrollX,
        right: rect.right + scrollX,
      },
      width: parseFloat(before.width),
      track: parseFloat(row.style.getPropertyValue('--track-width')),
      line: pageRgb(
        getComputedStyle(document.documentElement)
          .getPropertyValue('--line')
          .trim()
          .replace(
            /^#(..)(..)(..)$/,
            (_, r: string, g: string, b: string) =>
              `${parseInt(r, 16)},${parseInt(g, 16)},${parseInt(b, 16)}`,
          ),
      ),
      background: pageRgb(getComputedStyle(document.querySelector('.scenes')!).backgroundColor),
    };
  });
}

// Empty VELOCITY rows of Zigbee scenes: a 1px --line dash in the scales' bar pattern (8px under each
// bar, 3px gaps) over the bar row (12px into the second 23px grid row), as long as the scale it stands in for.
async function checkPlaceholders(page: Panel): Promise<void> {
  const placeholders = await page.call(measurePlaceholders);
  assertEquals(placeholders.length, 3, 'the VELOCITY row of three Zigbee scenes');
  const dpr = page.dpr;
  const height = await page.scrollHeight();
  const shot = await page.screenshot({ top: 0, left: 0, right: page.width, bottom: height });
  for (const [i, placeholder] of placeholders.entries()) {
    const name = `${page.width}px @${dpr}x placeholder ${i}`;
    const bars = (placeholder.track + SCALE_BAR_GAP) / SCALE_PITCH;
    assert(
      Number.isInteger(bars) && bars > 0,
      `${name}: --track-width ${placeholder.track}px is not a whole number of bars`,
    );
    assertEquals(placeholder.width, placeholder.track, `${name}: dash length`);
    const { row } = placeholder;
    assert([row.top, row.left].every(Number.isInteger), `${name}: row is not on whole pixels`);
    const lineY = row.top + 23 + 6 + 12;
    for (let x = 0; x < placeholder.track; x++) {
      const dash = x % SCALE_PITCH < SCALE_BAR_SIZE;
      for (let sub = 0; sub < dpr * dpr; sub++) {
        const px = shot.x(row.left + x) + (sub % dpr),
          py = shot.y(lineY) + Math.floor(sub / dpr);
        const pixel = shot.rgb(px, py);
        assert(
          distance(pixel, dash ? placeholder.line : placeholder.background) <= 8,
          `${name}: column ${x} should be ${dash ? 'dash' : 'background'} (${pixel})`,
        );
      }
      for (const y of [lineY - 1, lineY + 1]) {
        const pixel = shot.rgb(shot.x(row.left + x), shot.y(y) + (y > lineY ? 0 : dpr - 1));
        assert(
          distance(pixel, placeholder.background) <= 8,
          `${name}: column ${x} row ${y - lineY} should be background (${pixel})`,
        );
      }
    }
    const after = shot.rgb(shot.x(row.left + placeholder.track), shot.y(lineY));
    assert(
      distance(after, placeholder.background) <= 8,
      `${name}: dash runs past the scale length`,
    );
  }
}

eachPanel(
  'empty VELOCITY rows of Zigbee scenes show a horizontal dash in place of the scale',
  VIEWPORTS,
  SCALES,
  checkPlaceholders,
);
