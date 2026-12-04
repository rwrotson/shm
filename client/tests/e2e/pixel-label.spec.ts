// Pixel test for every `.pixel-label` on the panel (KEYS, parameter labels, scene numbers,
// titles): crisp Silkscreen at a multiple of 8px with caps exactly the label height, and marked characters drawn exactly from
// their bitmaps with a 1px gap and a 1px underline under the normal glyph's ink, all MARK_DROP
// below the cap top.
import { assert, assertEquals } from '../support/assert.ts';
import { eachPanel } from '../support/fixtures.ts';
import type { Panel } from '../support/panel.ts';
import { type Box, distance, inked, type Rgb, type Shot } from '../support/pixels.ts';
import {
  advances,
  CAP_HEIGHT,
  MARK_DROP,
  MARK_HEIGHT,
  markGlyphs,
  SIDE_BEARING,
} from '../../src/ui/pixel-label.ts';

const VIEWPORTS = [1493, 1440, 1001, 390];
const SCALES = [1, 2];
const REFERENCE_OFFSET = 40;

type Label = {
  text: string;
  box: Box;
  color: Rgb;
  size: number;
  integer: boolean;
  key?: { character: string; box: Box; mark: Box };
};

// Runs in the page.
function measureLabels(): Label[] {
  return (
    [...document.querySelectorAll<HTMLElement>('.pixel-label:not(.glyph-reference)')]
      // Labels on hidden scene screens (visibility: hidden) keep their boxes but draw nothing.
      .filter(
        (label) =>
          label.getBoundingClientRect().width > 0 &&
          label.checkVisibility({ visibilityProperty: true }),
      )
      .map((label) => {
        const full = label.getBoundingClientRect();
        // A name wider than its row cell (CONF rows) shows only what its clipping parent lets through.
        const clip = label.closest<HTMLElement>('.row-name')?.getBoundingClientRect();
        const rect = clip
          ? new DOMRect(
              full.left,
              full.top,
              Math.min(full.right, clip.right) - full.left,
              full.height,
            )
          : full;
        const key = label.querySelector<HTMLElement>('.pixel-key');
        return {
          text: label.textContent,
          box: pageBox(rect),
          color: pageRgb(getComputedStyle(label).color),
          size: parseFloat(getComputedStyle(label).fontSize),
          integer: [rect.left, rect.top, rect.right, rect.bottom].every(Number.isInteger),
          key: key
            ? {
                character: key.dataset.key!,
                box: pageBox(key.getBoundingClientRect()),
                mark: pageBox(key.querySelector('svg')!.getBoundingClientRect()),
              }
            : undefined,
        };
      })
  );
}

// Runs in the page: below every marked label, the same label with the marked character as plain text.
function placeReferences(offset: number): void {
  for (const label of document.querySelectorAll<HTMLElement>('.pixel-label')) {
    const key = label.querySelector<HTMLElement>('.pixel-key');
    if (
      !key ||
      label.getBoundingClientRect().width === 0 ||
      !label.checkVisibility({ visibilityProperty: true })
    )
      continue;
    const rect = label.getBoundingClientRect();
    const copy = label.cloneNode(true) as HTMLElement;
    copy.querySelector('.pixel-key')!.replaceWith(key.dataset.key!);
    let element: HTMLElement | null = label,
      background = 'pageRgb(16, 16, 15)';
    while (element) {
      const color = getComputedStyle(element).backgroundColor;
      if (color !== 'rgba(0, 0, 0, 0)') {
        background = color;
        break;
      }
      element = element.parentElement;
    }
    copy.classList.add('glyph-reference');
    Object.assign(copy.style, {
      position: 'absolute',
      zIndex: '1000',
      boxSizing: 'content-box',
      padding: '4px',
      background,
      color: getComputedStyle(label).color,
      left: `${rect.left + scrollX - 4}px`,
      top: `${rect.top + scrollY + offset - 4}px`,
    });
    document.body.append(copy);
  }
}

// The most frequent colour that is not the text colour.
function background(shot: Shot, region: Box, color: Rgb): Rgb {
  const counts = new Map<string, number>();
  for (let y = region.top; y < region.bottom; y++) {
    for (let x = region.left; x < region.right; x++) {
      const pixel = shot.rgb(x, y);
      if (distance(pixel, color) <= 8) continue;
      const key = pixel.join();
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
  }
  const [best] = [...counts].sort((a, b) => b[1] - a[1]);
  return best[0].split(',').map(Number) as Rgb;
}

function deviceBox(shot: Shot, box: Box): Box {
  return {
    top: shot.y(box.top),
    bottom: shot.y(box.bottom),
    left: shot.x(box.left),
    right: shot.x(box.right),
  };
}

function render(rows: boolean[][]): string {
  return rows.map((row) => row.map((ink) => (ink ? '#' : '.')).join('')).join('\n');
}

async function checkLabels(page: Panel, screen = 'ctrl'): Promise<void> {
  const labels = await page.call(measureLabels);
  // NEW and its N keycap, KEYS and its K keycap + per scene: number, title, 5 tabs, status + parameter labels (5 on strip scenes, MASK, LAMP +
  // 3 on Zigbee scenes) + PSU and LOG. Other screens: at least the tabs and some rows on every card.
  if (screen === 'ctrl')
    // NEW's label is hidden on narrow screens.
    assertEquals(
      labels.length,
      (page.width <= 620 ? 3 : 4) + 5 * 2 + 5 * 5 + 5 + 2 * 5 + 3 * 5 + 2,
      'pixel label count',
    );
  else assert(labels.length > 2 + 5 * 8 + 2, `${screen}: screen labels are missing`);
  const height = await page.scrollHeight();
  const page_ = { top: 0, left: 0, right: page.width, bottom: height };
  const shot = await page.screenshot(page_);
  await page.call(placeReferences, REFERENCE_OFFSET);
  const reference = await page.screenshot({ ...page_, bottom: height + REFERENCE_OFFSET + 8 });
  await page.evaluate(
    `document.querySelectorAll(".glyph-reference").forEach(copy => copy.remove())`,
  );
  const dpr = page.dpr;

  for (const label of labels) {
    const name = `${page.width}px @${dpr}x "${label.text}"`;
    assert(label.integer, `${name}: label box ${JSON.stringify(label.box)} is not on whole pixels`);
    const region = deviceBox(shot, label.box);
    // Silkscreen caps are 10/16em; only multiples of 8px put the font's pixels on whole pixels.
    assertEquals(label.size % 8, 0, `${name}: font size ${label.size}px is not a multiple of 8`);
    assertEquals(
      region.bottom - region.top,
      ((label.size * 10) / 16) * dpr,
      `${name}: label height`,
    );
    if (label.key) assertEquals(label.size, 16, `${name}: marked labels are 16px`);
    const back = background(shot, region, label.color);
    const ink = (s: Shot, x: number, y: number) =>
      distance(s.rgb(x, y), label.color) < distance(s.rgb(x, y), back);

    // The underline of a marked character lies MARK_DROP below the label box.
    const drop = label.key ? MARK_DROP * dpr : 0;
    const cell = label.key ? deviceBox(shot, label.key.box) : undefined;
    const inCell = (x: number) => cell !== undefined && x >= cell.left && x < cell.right;

    // 1. Crisp: every pixel is either the text colour or the background, no anti-aliasing.
    for (let y = region.top; y < region.bottom + drop; y++) {
      for (let x = region.left; x < region.right; x++) {
        const pixel = shot.rgb(x, y);
        assert(
          distance(pixel, label.color) <= 8 || distance(pixel, back) <= 8,
          `${name}: half-tone pixel ${pixel} at ${x - region.left},${y - region.top} (text ${label.color}, background ${back})`,
        );
      }
    }

    // 2. Caps outside the marked cell fill the label exactly: ink on its first and last device row, none above or below.
    const rows = [];
    for (let y = region.top - dpr; y < region.bottom + dpr; y++) {
      for (let x = region.left; x < region.right; x++) {
        if (!inCell(x) && ink(shot, x, y)) {
          rows.push(y);
          break;
        }
      }
    }
    // Silkscreen's underscore (device names in CONF) is the one glyph that lies 1px under the caps.
    const below = label.text.includes('_') ? dpr : 0;
    assertEquals(
      [rows[0], rows.at(-1)],
      [region.top, region.bottom - 1 + below],
      `${name}: caps rows`,
    );

    if (!label.key) continue;
    const { character } = label.key;
    const cellWidth = label.key.box.right - label.key.box.left;
    assertEquals(
      cellWidth,
      advances[character],
      `${name}: cell of ${character} must keep the normal glyph advance`,
    );
    assertEquals(cell!.top, region.top, `${name}: marked cell top`);

    // 3. The marked cell is exactly: an empty row, the bitmap centred over the underline, a gap row
    //    on the bottom cap row and the underline under the caps, spanning the normal glyph's ink.
    const bitmap = markGlyphs[character];
    const offset = (cellWidth - bitmap[0].length) / 2;
    assert(
      Number.isInteger(offset),
      `${name}: ${character} bitmap cannot be centred on whole pixels`,
    );
    const expected: boolean[][] = [],
      actual: boolean[][] = [];
    for (let row = 0; row < (CAP_HEIGHT + MARK_DROP) * dpr; row++) {
      const cssRow = Math.floor(row / dpr) - MARK_DROP;
      expected.push([]);
      actual.push([]);
      for (let column = 0; column < cellWidth * dpr; column++) {
        const cssColumn = Math.floor(column / dpr);
        const glyph =
          cssRow >= 0 && cssRow < MARK_HEIGHT && bitmap[cssRow][cssColumn - offset] === '#';
        const underline =
          cssRow === CAP_HEIGHT - 1 &&
          cssColumn >= SIDE_BEARING &&
          cssColumn < cellWidth - SIDE_BEARING;
        expected[row].push(glyph || underline);
        actual[row].push(ink(shot, cell!.left + column, cell!.top + row));
      }
    }
    assertEquals(
      render(actual),
      render(expected),
      `${name}: marked ${character} differs from its bitmap\n${render(actual)}\nexpected\n${render(expected)}\n`,
    );

    // 4. Against the same label with the character unmarked: nothing outside the marked cell moves.
    const shift = REFERENCE_OFFSET * dpr;
    for (let y = region.top; y < region.bottom; y++) {
      for (let x = region.left; x < region.right; x++) {
        if (inCell(x)) continue;
        const a = shot.rgb(x, y),
          b = reference.rgb(x, y + shift);
        assert(
          distance(a, b) <= 8,
          `${name}: pixel ${x - region.left},${y - region.top} outside the marked cell differs from the unmarked label`,
        );
      }
    }
    // The underline lies MARK_DROP under the bottom cap row and spans the normal glyph's full ink width.
    const bottom = region.bottom - 1 + drop;
    const normalColumns = [],
      underlineColumns = [];
    for (let x = cell!.left; x < cell!.right; x++) {
      for (let y = region.top; y < region.bottom; y++) {
        if (ink(reference, x, y + shift)) {
          normalColumns.push(x);
          break;
        }
      }
      if (ink(shot, x, bottom)) underlineColumns.push(x);
    }
    assertEquals(
      [underlineColumns[0], underlineColumns.at(-1)],
      [normalColumns[0], normalColumns.at(-1)],
      `${name}: underline must span the normal ${character}'s ink`,
    );
    const normalTop = [];
    for (let y = region.top - dpr; y < region.bottom; y++) {
      for (let x = cell!.left; x < cell!.right; x++) {
        if (ink(reference, x, y + shift)) {
          normalTop.push(y);
          break;
        }
      }
    }
    // 5. The normal glyph starts at the label top and the mark exactly MARK_DROP below it.
    assertEquals(normalTop[0], region.top, `${name}: normal ${character} top`);
    const markTop = actual.findIndex((row) => row.some(Boolean));
    assertEquals(markTop, MARK_DROP * dpr, `${name}: marked ${character} top`);
  }
}

eachPanel(
  'pixel labels: crisp caps and marked characters drawn from their bitmaps',
  VIEWPORTS,
  SCALES,
  async (page) => {
    await checkLabels(page);
    // Every screen's rows: slots, devices, schedule entries and the TIME editor.
    for (const screen of ['save', 'load', 'conf', 'time', 'editor']) {
      await page.evaluate(
        screen === 'editor'
          ? `document.querySelectorAll('.screen-time [data-action="add"]').forEach(button => button.click())`
          : `document.querySelectorAll('.scene-tab[data-screen="${screen}"]').forEach(tab => tab.click())`,
      );
      await page.evaluate(`document.activeElement?.blur?.()`);
      await page.frame();
      await checkLabels(page, screen);
    }
    await page.evaluate(
      `document.querySelectorAll('.scene-tab[data-screen="ctrl"]').forEach(tab => tab.click())`,
    );
  },
);

type Topbar = {
  fresh: Box;
  freshIcon: Box;
  summary: Box;
  icon: Box;
  iconLabel: Box;
  keys: Box;
  status: Box;
  zones: Box;
};

// Runs in the page: sets the connection text and measures the page header.
function measureTopbar(text: string): Topbar {
  document.querySelector('#connection span:last-child')!.textContent = text;
  return {
    fresh: pageBox(document.querySelector('.new-scene')!),
    freshIcon: pageBox(document.querySelector('.new-scene .key-icon')!),
    summary: pageBox(document.querySelector('.keymap summary')!),
    icon: pageBox(document.querySelector('.keymap .key-icon')!),
    iconLabel: pageBox(document.querySelector('.keymap .key-icon .pixel-label')!),
    keys: pageBox(document.querySelector('.keymap summary > .pixel-label')!),
    status: pageBox(document.querySelector('#connection')!),
    zones: pageBox(document.querySelector('#scenes')!),
  };
}

// KEYS sits left of the connection status, on whole pixels that do not depend on the status text,
// and its K keycap is a 1px frame with a 2px bottom edge whose K shares the caps rows of KEYS.
async function checkTopbar(page: Panel): Promise<void> {
  const dpr = page.dpr;
  const name = `${page.width}px @${dpr}x`;
  const bars: Topbar[] = [];
  for (const text of ['CONNECTING', 'CONNECTED', 'DISCONNECTED', 'RECONNECTING'])
    bars.push(await page.call(measureTopbar, text));
  const [bar] = bars;
  for (const [i, other] of bars.entries()) {
    assertEquals(other.summary, bar.summary, `${name}: KEYS moves with status text ${i}`);
    assertEquals(other.fresh, bar.fresh, `${name}: NEW moves with status text ${i}`);
    assert(other.status.left > other.summary.right, `${name}: status must be right of KEYS`);
    assertEquals(
      other.status.right,
      bar.zones.right,
      `${name}: status must end at the right edge of the scenes`,
    );
  }
  assert(
    [bar.summary.left, bar.icon.left, bar.icon.top, bar.keys.left, bar.keys.top].every(
      Number.isInteger,
    ),
    `${name}: KEYS is not on whole pixels ${JSON.stringify(bar)}`,
  );
  assertEquals(
    [bar.icon.right - bar.icon.left, bar.icon.bottom - bar.icon.top],
    [14, 16],
    `${name}: keycap size`,
  );
  // NEW: left of KEYS, on whole pixels, with the keycap on the same rows as KEYS's.
  assert(bar.fresh.right <= bar.summary.left, `${name}: NEW must be left of KEYS`);
  assert(
    [bar.fresh.left, bar.freshIcon.left, bar.freshIcon.top].every(Number.isInteger),
    `${name}: NEW is not on whole pixels ${JSON.stringify(bar)}`,
  );
  assertEquals(
    [bar.freshIcon.top, bar.freshIcon.bottom, bar.freshIcon.right - bar.freshIcon.left],
    [bar.icon.top, bar.icon.bottom, 16],
    `${name}: NEW keycap vs KEYS keycap`,
  );
  assertEquals(
    [bar.iconLabel.top, bar.iconLabel.bottom],
    [bar.keys.top, bar.keys.bottom],
    `${name}: keycap K vs KEYS rows`,
  );

  await page.frame();
  const shot = await page.screenshot({
    top: 0,
    left: 0,
    right: page.width,
    bottom: bar.icon.bottom + 10,
  });
  const icon = deviceBox(shot, bar.icon);
  const back = shot.rgb(icon.left - 2 * dpr, icon.top);
  const column = { ...icon, top: icon.top - 2 * dpr, bottom: icon.bottom + 2 * dpr };
  // Frame rows on the left edge: the full height; inside: top frame row, K caps, bottom edge rows.
  const left = { ...column, right: icon.left + dpr };
  const leftRows = inked(shot, left, back, 'rows');
  assertEquals(
    [leftRows[0], leftRows.at(-1)],
    [icon.top, icon.bottom - 1],
    `${name}: keycap frame rows`,
  );
  const middle = { ...column, left: icon.left + dpr, right: icon.right - dpr };
  const rows = inked(shot, middle, back, 'rows');
  const caps = shot.y(bar.keys.top);
  const expected = [
    ...Array.from({ length: dpr }, (_, i) => icon.top + i),
    ...Array.from({ length: 10 * dpr }, (_, i) => caps + i),
    ...Array.from({ length: 2 * dpr }, (_, i) => icon.bottom - 2 * dpr + i),
  ];
  assertEquals(rows, expected, `${name}: keycap rows (1px top frame, K caps, 2px bottom edge)`);
  const inner = {
    top: caps,
    bottom: caps + 10 * dpr,
    left: icon.left + dpr,
    right: icon.right - dpr,
  };
  const columns = inked(shot, inner, back, 'columns');
  assertEquals(
    columns[0] - inner.left,
    inner.right - 1 - columns.at(-1)!,
    `${name}: keycap K is not centred`,
  );
}

eachPanel(
  'page header: KEYS with its K keycap left of the status, on fixed whole pixels',
  [1493, 390],
  SCALES,
  checkTopbar,
);
