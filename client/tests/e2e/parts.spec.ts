// CTRL columns: a scene with several parts shows its HUE, SATURATION and BRIGHTNESS (strips also
// EFFECT and VELOCITY) side by side, one complete fader row per part. Pixel geometry of one, two and
// three parts at 375, 1440 and 1493 px, the part headers and colour squares, keyboard navigation
// across columns and scenes, and PATCHes of one column. Setup: tests/support/parts.ts.
import { assert, assertEquals } from '../support/assert.ts';
import { eachPanel, partsTest } from '../support/fixtures.ts';
import { type Panel, sleep } from '../support/panel.ts';
import { type Box, distance, type Rgb } from '../support/pixels.ts';
import { sceneHex } from '../../src/core/color.ts';
import {
  gapTickLefts,
  PART_GAP_MIN,
  SCALE_BAR_GAP,
  SCALE_PITCH,
  zoneBoundaries,
} from '../../src/core/scale.ts';

const VIEWPORTS = [375, 1440, 1493];
const SCALES = [1, 2];

type Column = {
  part: number;
  row: Box;
  track: Box;
  rest: string;
  label: string;
  labelBox: Box;
  labelInteger: boolean;
  labelSize: number;
  mark: string | null;
  value: string;
  valueBox: Box;
  ticks: number[];
  white: boolean;
  fill: number;
};
type Row = { field: string; columns: Column[] };
type Card = {
  id: string;
  box: Box;
  controls: Box;
  parts: number;
  rows: Row[];
  heads: { text: string; box: Box }[];
  preview: Box;
  orbs: { box: Box; glyph: boolean }[];
  hex: string;
  hexOverflow: boolean;
  compact: boolean;
  background: Rgb;
};

// Runs in the page.
function measure(): Card[] {
  const style = document.createElement('style');
  style.textContent = '*{animation:none!important;transition:none!important}';
  document.head.append(style);
  const background = pageRgb(getComputedStyle(document.querySelector('.scenes')!).backgroundColor);
  return [...document.querySelectorAll<HTMLElement>('.scene-card[data-scene]')].map((card) => {
    const rows = ['effect', 'velocity', 'hue', 'saturation', 'brightness']
      .map((field) => ({
        field,
        columns: [...card.querySelectorAll<HTMLElement>(`.slider-${field}`)].map((row, i) => {
          const label = row.querySelector<HTMLElement>('.slider-label .pixel-label')!;
          const track = row.querySelector<HTMLElement>('.scale-track')!;
          const value = row.querySelector<HTMLElement>('.slider-value')!;
          const input = row.querySelector<HTMLInputElement>('input')!;
          const labelRect = label.getBoundingClientRect();
          const trackLeft = track.getBoundingClientRect().left;
          return {
            part: Number(input.dataset.part ?? 1) || i + 1,
            row: pageBox(row),
            track: pageBox(track),
            rest: row.style.getPropertyValue('--track-rest'),
            label: label.textContent,
            labelBox: pageBox(labelRect),
            labelInteger: [labelRect.left, labelRect.top, labelRect.right, labelRect.bottom].every(
              Number.isInteger,
            ),
            labelSize: parseFloat(getComputedStyle(label).fontSize),
            mark: label.querySelector<HTMLElement>('.pixel-key')?.dataset.key ?? null,
            value: value.textContent,
            valueBox: pageBox(value),
            ticks: [...row.querySelectorAll<HTMLElement>('.zone-tick')].map(
              (tick) => tick.getBoundingClientRect().left - trackLeft,
            ),
            fill: input.valueAsNumber / Number(input.max),
            white: row.classList.contains('is-white') || card.classList.contains('is-white'),
          };
        }),
      }))
      .filter((row) => row.columns.length > 0);
    const hex = card.querySelector<HTMLElement>('.preview-hex')!;
    return {
      id: card.dataset.scene!,
      box: pageBox(card),
      controls: pageBox(card.querySelector('.controls')!),
      parts: card.querySelectorAll('.part-head').length || 1,
      rows,
      heads: [...card.querySelectorAll<HTMLElement>('.part-head')].map((head) => ({
        text: head.textContent,
        box: pageBox(head.querySelector('.pixel-label')!),
      })),
      preview: pageBox(card.querySelector('.color-preview')!),
      orbs: [...card.querySelectorAll<HTMLElement>('.color-orb')].map((orb) => ({
        box: pageBox(orb),
        glyph: orb.querySelector('svg') !== null,
      })),
      hex: hex.textContent,
      hexOverflow: hex.scrollWidth > hex.clientWidth,
      compact: hex.classList.contains('is-compact'),
      background,
    };
  });
}

const LABELS: Record<string, [string, string]> = {
  effect: ['EFFECT', 'EFF'],
  velocity: ['VELOCITY', 'VEL'],
  hue: ['HUE', 'HUE'],
  saturation: ['SATURATION', 'SAT'],
  brightness: ['BRIGHTNESS', 'BRI'],
};
const HEADS: Record<string, string[]> = {
  strip_b: ['1', '2'],
  zigbee_a: ['1·2·3', '4·5'],
  zigbee_b: ['1', '2', '3'],
};
const PART_COUNT: Record<string, number> = { strip_b: 2, zigbee_a: 2, zigbee_b: 3 };

const whole = (box: Box): boolean =>
  [box.top, box.bottom, box.left, box.right].every(Number.isInteger);

async function checkColumns(page: Panel): Promise<void> {
  const cards = await page.call(measure);
  const dpr = page.dpr;
  const shot = await page.screenshot({
    top: 0,
    left: 0,
    right: page.width,
    bottom: await page.scrollHeight(),
  });
  const by = Object.fromEntries(cards.map((card) => [card.id, card]));
  const offset = (card: Card, field: string): number =>
    card.rows.find((row) => row.field === field)!.columns[0].row.top - card.box.top;

  for (const card of cards) {
    const name = `${page.width}px @${dpr}x ${card.id}`;
    const count = PART_COUNT[card.id] ?? 1;
    assertEquals(card.parts, count, `${name}: part count`);
    assertEquals(card.orbs.length, count, `${name}: colour squares`);
    for (const row of card.rows) {
      const rowName = `${name} ${row.field}`;
      assertEquals(row.columns.length, count, `${rowName}: columns`);
      const [full, short] = LABELS[row.field];
      const widths = new Set(row.columns.map((column) => column.track.right - column.track.left));
      assertEquals(widths.size, 1, `${rowName}: every column has the same scale`);
      const gaps: number[] = [];
      for (const [i, column] of row.columns.entries()) {
        const colName = `${rowName} column ${i + 1}`;
        assertEquals(column.part, i + 1, `${colName}: part number`);
        assert(whole(column.track) && whole(column.row), `${colName}: not on whole pixels`);
        const bars = (column.track.right - column.track.left + SCALE_BAR_GAP) / SCALE_PITCH;
        assert(Number.isInteger(bars) && bars >= 5, `${colName}: ${bars} bars is not whole`);
        // Columns are as wide as their scale (the leftover goes to the gaps); a lone part keeps the old rest.
        if (count > 1) {
          assertEquals(column.rest, '0px', `${colName}: no leftover beyond the last bar`);
          assertEquals(column.row.right, column.track.right, `${colName}: row is the scale wide`);
        }
        // The label: shortened with several parts, whole-pixel, marked, clear of the readout.
        assertEquals(column.label, count > 1 ? short : full, `${colName}: label`);
        assert(column.labelInteger && column.labelSize === 16, `${colName}: label geometry`);
        assertEquals(column.labelBox.bottom - column.labelBox.top, 10, `${colName}: label height`);
        assertEquals(column.mark, short[0], `${colName}: marked shortcut letter`);
        assert(column.labelBox.right <= column.valueBox.left, `${colName}: label meets readout`);
        assert(
          Math.abs(column.valueBox.right - column.track.right) < 1,
          `${colName}: readout ends at the last square`,
        );
        if (row.field === 'effect') {
          assertEquals(
            column.ticks,
            gapTickLefts(zoneBoundaries(5), bars),
            `${colName}: effect ticks, one per gap`,
          );
        }
        if (i > 0) gaps.push(column.track.left - row.columns[i - 1].track.right);
        // Pixels: 8 px bars with 3 px gaps along the middle of the scale, background between columns.
        const y = shot.y(column.track.top + 4);
        for (let x = 0; x < column.track.right - column.track.left; x++) {
          const pixel = shot.rgb(shot.x(column.track.left + x), y);
          // The fader thumb (7 px wide) covers the scale at the fill boundary.
          const width = column.track.right - column.track.left;
          if (Math.abs(x - column.fill * width) < 6) continue;
          const bar = x % SCALE_PITCH < 8;
          assert(
            bar ? distance(pixel, card.background) > 8 : distance(pixel, card.background) <= 8,
            `${colName}: x=${x} should be ${bar ? 'a bar' : 'a gap'} (${pixel})`,
          );
        }
        if (i > 0) {
          const previous = row.columns[i - 1].track.right;
          for (let x = previous; x < column.track.left; x++) {
            const pixel = shot.rgb(shot.x(x), y);
            assert(distance(pixel, card.background) <= 8, `${colName}: border at ${x} (${pixel})`);
          }
        }
      }
      assert(
        gaps.every((gap) => Number.isInteger(gap) && gap >= PART_GAP_MIN && gap === gaps[0]),
        `${rowName}: gaps ${gaps.join(',')} are whole, equal and at least ${PART_GAP_MIN}px`,
      );
      assert(
        row.columns.at(-1)!.track.right <= card.controls.right,
        `${rowName}: columns leave the card`,
      );
    }
    // Headers: the scene numbers of each part's devices, over the columns.
    if (count > 1) {
      assertEquals(
        card.heads.map((head) => head.text),
        HEADS[card.id],
        `${name}: headers`,
      );
      const first = card.rows[0].columns;
      for (const [i, head] of card.heads.entries()) {
        assert(whole(head.box), `${name}: header ${i + 1} not on whole pixels`);
        assertEquals(head.box.left, first[i].track.left, `${name}: header ${i + 1} column`);
        assertEquals(head.box.bottom - head.box.top, 10, `${name}: header height`);
      }
    } else {
      assertEquals(card.heads, [], `${name}: a lone part has no header`);
    }
    // The COLOR row: a square per part (34×34, 3 px apart, at the row's end) and one hex per part.
    assert(!card.hexOverflow, `${name}: hex readout overflows`);
    assert(
      new RegExp(`^#[0-9A-F]{6}(/#[0-9A-F]{6}){${count - 1}}$`).test(card.hex),
      `${name}: hex ${card.hex}`,
    );
    for (const [i, orb] of card.orbs.entries()) {
      // Left edge whole; the top keeps the half pixel the one-part square has (centred in the 88px row).
      assert(Number.isInteger(orb.box.left), `${name}: square ${i + 1} left not whole`);
      assertEquals(orb.box.top, card.orbs[0].box.top, `${name}: squares share a row`);
      assertEquals(orb.box.top - card.preview.top, 26.5, `${name}: square row position`);
      assertEquals(
        [orb.box.right - orb.box.left, orb.box.bottom - orb.box.top],
        [34, 34],
        `${name}: square ${i + 1} size`,
      );
      if (i > 0) assertEquals(orb.box.left - card.orbs[i - 1].box.right, 3, `${name}: square gap`);
    }
    assertEquals(card.orbs.at(-1)!.box.right, card.preview.right, `${name}: squares end the row`);
  }

  // Rows stay level with the neighbouring scenes': the header floats in the row gap.
  for (const field of ['hue', 'saturation', 'brightness'])
    assertEquals(
      [offset(by.zigbee_a, field), offset(by.zigbee_b, field)],
      [offset(by.zigbee_c, field), offset(by.zigbee_c, field)],
      `${page.width}px: ${field} row level with a one-part scene`,
    );
  for (const field of ['effect', 'velocity', 'hue'])
    assertEquals(
      offset(by.strip_b, field),
      offset(by.strip_a, field),
      `${page.width}px: strip ${field} row level`,
    );

  // Squares: each part's own colour (white for saturation 0 on Zigbee); strips carry an effect glyph
  // per part with an effect (rainbow, pulse), and the Zigbee scenes none.
  const colors: Record<string, [boolean, number, number][]> = {
    zigbee_a: [
      [true, 10, 100],
      [true, 200, 40],
    ],
    zigbee_b: [
      [true, 0, 100],
      [true, 120, 100],
      [true, 240, 0],
    ],
  };
  for (const [id, parts] of Object.entries(colors)) {
    for (const [i, [zigbee, hue, saturation]] of parts.entries()) {
      const { box, glyph } = by[id].orbs[i];
      const expected = sceneHex(zigbee, hue, saturation);
      const rgb = expected.match(/\w\w/g)!.map((v) => parseInt(v, 16)) as Rgb;
      const pixel = shot.rgb(shot.x(box.left + 3), shot.y(box.top + 3));
      assert(distance(pixel, rgb) <= 8, `${id} square ${i + 1} is ${pixel}, not ${expected}`);
      assert(!glyph, `${id} square ${i + 1} has an effect glyph`);
    }
  }
  assertEquals(
    by.strip_b.orbs.map((orb) => orb.glyph),
    [true, true],
    'strip_b squares carry their effect glyphs',
  );
  assertEquals(by.strip_a.orbs.length, 1, 'a one-part strip keeps one square');
}

eachPanel(
  'CTRL columns: whole-pixel geometry of 1, 2 and 3 parts',
  VIEWPORTS,
  SCALES,
  checkColumns,
  partsTest,
);

// --- Keyboard and PATCHes -------------------------------------------------------------------------

const focused = (page: Panel): Promise<string> =>
  page.evaluate<string>(
    `(e => e ? (e.closest('.scene-card')?.dataset.scene ?? '') + ':' + (e.dataset.field ?? e.dataset.key) + (e.dataset.part ? ':' + e.dataset.part : '') : '')(document.activeElement)`,
  );
const focus = (page: Panel, id: string, field: string, part?: number) =>
  page.evaluate(
    `document.querySelector('.scene-card[data-scene="${id}"] input[data-field="${field}"]${part ? `[data-part="${part}"]` : ''}').focus()`,
  );
const value = (page: Panel, id: string, field: string, part: number) =>
  page.evaluate<string>(
    `document.querySelector('.scene-card[data-scene="${id}"] input[data-field="${field}"]${part ? `[data-part="${part}"]` : ''}').closest('.slider-row').querySelector('.slider-value').textContent`,
  );

eachPanel(
  '← → walk the columns, then the adjacent scene; H S B E V keep the column; ↑ ↓ stay in it',
  [1440],
  [1],
  async (page) => {
    // Scene order: strip_a, strip_b (2 parts), zigbee_a (2), zigbee_b (3), zigbee_c.
    await focus(page, 'zigbee_a', 'hue', 2);
    assertEquals(await focused(page), 'zigbee_a:hue:2', 'start in the second column');
    await page.press('ArrowDown');
    assertEquals(await focused(page), 'zigbee_a:saturation:2', '↓ stays in the column');
    await page.press('ArrowDown');
    assertEquals(await focused(page), 'zigbee_a:brightness:2', '↓ again');
    await page.press('ArrowUp');
    await page.press('ArrowUp');
    assertEquals(await focused(page), 'zigbee_a:hue:2', '↑ ↑ back to HUE');
    await page.press('ArrowLeft');
    assertEquals(await focused(page), 'zigbee_a:hue:1', '← to the first column');
    await page.press('ArrowRight');
    await page.press('ArrowRight');
    assertEquals(
      await focused(page),
      'zigbee_b:hue:1',
      '→ from the last column enters the next scene at its first',
    );
    await page.press('ArrowRight');
    await page.press('ArrowRight');
    assertEquals(await focused(page), 'zigbee_b:hue:3', '→ → to its third column');
    await page.press('ArrowRight');
    assertEquals(await focused(page), 'zigbee_c:hue', '→ into a one-part scene');
    await page.press('ArrowLeft');
    assertEquals(
      await focused(page),
      'zigbee_b:hue:3',
      '← enters the previous scene at its last column',
    );
    await page.press('ArrowLeft');
    await page.press('ArrowLeft');
    await page.press('ArrowLeft');
    assertEquals(
      await focused(page),
      'zigbee_a:hue:2',
      '← from the first column enters at the last',
    );

    // Letters focus the field in the current column; from elsewhere the first column.
    await page.press('b');
    assertEquals(await focused(page), 'zigbee_a:brightness:2', 'B keeps the column');
    await page.press('s');
    assertEquals(await focused(page), 'zigbee_a:saturation:2', 'S keeps the column');
    await page.press('3');
    assertEquals(await focused(page), 'zigbee_a:power', 'scene number focuses its power box');
    await page.press('h');
    assertEquals(
      await focused(page),
      'zigbee_a:hue:1',
      'H from elsewhere starts in the first column',
    );

    // Strips: EFFECT and VELOCITY are columns too; from a strip's last column the next scene has no
    // EFFECT, so the move lands on the control of the same CTRL row (MASK).
    await focus(page, 'strip_b', 'effect', 1);
    await page.press('ArrowRight');
    assertEquals(await focused(page), 'strip_b:effect:2', '→ in the EFFECT row');
    await page.press('v');
    assertEquals(await focused(page), 'strip_b:velocity:2', 'V keeps the column');
    await page.press('ArrowUp');
    assertEquals(await focused(page), 'strip_b:effect:2', '↑ to EFFECT in the same column');
    await page.press('ArrowRight');
    assertEquals(await focused(page), 'zigbee_a:mask', '→ to the MASK row of a Zigbee scene');
    await page.press('ArrowDown');
    assertEquals(await focused(page), 'zigbee_a:lamp-mode', '↓ through LAMP');
    await page.press('ArrowDown');
    assertEquals(await focused(page), 'zigbee_a:hue:1', '↓ into the columns');

    // A strip with one part and a strip with two share the same keys.
    await focus(page, 'strip_a', 'hue');
    await page.press('ArrowLeft');
    assertEquals(await focused(page), 'strip_a:hue', '← at the edge of the grid stays');
    await page.press('ArrowRight');
    assertEquals(
      await focused(page),
      'strip_b:hue:1',
      '→ from a one-part strip enters the first column',
    );
  },
  partsTest,
);

eachPanel(
  'a column sends only its own part and one column does not block another',
  [1440],
  [1],
  async (page) => {
    await focus(page, 'zigbee_a', 'hue', 1);
    const before = page.patches.length;
    await page.press('Shift+ArrowRight');
    await focus(page, 'zigbee_a', 'brightness', 2);
    await page.press('Shift+ArrowLeft');
    // The queue merges edits that wait together, so the second step starts after the first is sent.
    await page.waitForPatches(before + 2);
    await page.press('Shift+ArrowLeft');
    await page.waitForPatches(before + 3);
    const sent = page.patches.slice(before).map(({ zone, patch }) => ({ zone, patch }));
    assertEquals(
      sent.map(({ patch }) => Object.keys(patch.parts ?? {})),
      [['1'], ['2'], ['2']],
      'each PATCH names one part',
    );
    assertEquals(
      Object.keys((sent[0].patch.parts as Record<string, object>)['1']),
      ['hue'],
      'column 1 sends its hue',
    );
    assertEquals(
      Object.keys((sent[1].patch.parts as Record<string, object>)['2']),
      ['brightness'],
      'column 2 sends its brightness',
    );
    assertEquals(sent[0].patch.power, undefined, 'a parameter edit never sends power');
    // The columns show their own values: column 2 moved twice, column 1 once, neither other's.
    assertEquals(await value(page, 'zigbee_a', 'hue', 2), '71', 'column 2 hue is untouched');
    assertEquals(await value(page, 'zigbee_a', 'hue', 1), '5', 'column 1 hue moved one step');
    // LOG names the part after the first.
    const log = await page.evaluate<string>(
      `document.querySelector('#log li:last-child').textContent`,
    );
    assert(log.includes('p2.bri='), `LOG row: ${log}`);

    // Pointer: holding column 1 while column 2 is edited sends both, each with its own part only.
    const box = await page.evaluate<Box>(
      `(e => { e.scrollIntoView({ block: 'center' }); const r = e.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right }; })(document.querySelector('.scene-card[data-scene="zigbee_b"] input[data-field="saturation"][data-part="1"]'))`,
    );
    const count = page.patches.length;
    await page.page.mouse.move(box.left + 20, (box.top + box.bottom) / 2);
    await page.page.mouse.down();
    await page.page.mouse.move(box.left + 40, (box.top + box.bottom) / 2);
    await focus(page, 'zigbee_b', 'brightness', 3);
    await page.press('Shift+ArrowLeft');
    await page.page.mouse.move(box.left + 50, (box.top + box.bottom) / 2);
    await page.page.mouse.up();
    const sentParts = () =>
      new Set(page.patches.slice(count).flatMap(({ patch }) => Object.keys(patch.parts ?? {})));
    for (
      let attempt = 0;
      attempt < 100 && !(sentParts().has('1') && sentParts().has('3'));
      attempt++
    )
      await sleep(20);
    assertEquals(
      [...sentParts()].sort(),
      ['1', '3'],
      'both columns were sent, each to its own part',
    );
    // Adjacent edits may share a request, but each part carries only its own field.
    const fields = new Map<string, Set<string>>();
    for (const { patch } of page.patches.slice(count))
      for (const [part, values] of Object.entries(patch.parts as Record<string, object>))
        for (const field of Object.keys(values))
          (fields.get(part) ?? fields.set(part, new Set()).get(part)!).add(field);
    assertEquals([...fields.get('1')!], ['saturation'], 'column 1 sent only its saturation');
    assertEquals([...fields.get('3')!], ['brightness'], 'column 3 sent only its brightness');
  },
  partsTest,
);

eachPanel(
  'LAMP mode edits the own values of the lamp in its column and highlights that column',
  [1440],
  [1],
  async (page) => {
    const card = `document.querySelector('.scene-card[data-scene="zigbee_a"]')`;
    const lampColumns = () =>
      page.evaluate<string[]>(
        `[...${card}.querySelectorAll('.is-lamp-part')].map(e => (e.dataset.part ?? e.querySelector('input').dataset.field + ':' + e.querySelector('input').dataset.part))`,
      );
    await page.press('3');
    await page.press('l');
    assertEquals(await focused(page), 'zigbee_a:mask', 'L focuses MASK');
    assertEquals(
      await lampColumns(),
      ['1', 'hue:1', 'saturation:1', 'brightness:1'],
      'lamp 1 belongs to column 1: its header and H S B rows are accented',
    );
    const before = page.patches.length;
    await focus(page, 'zigbee_a', 'hue', 1);
    await page.press('Shift+ArrowRight');
    await focus(page, 'zigbee_a', 'hue', 2);
    await page.press('Shift+ArrowRight');
    await page.waitForPatches(before + 2);
    const [own, scene] = page.patches.slice(before).map(({ patch }) => patch);
    assertEquals(Object.keys(own), ['lamps'], 'column 1 edits the lamp');
    assertEquals(Object.keys(scene.parts!), ['2'], 'column 2 edits its part');
    // Move the cursor to lamp 4 (column 2): the highlight and the lamp column follow.
    await focus(page, 'zigbee_a', 'mask');
    for (let i = 0; i < 70; i++) await page.press('Shift+ArrowRight');
    assertEquals(
      await page
        .evaluate<string>(`${card}.querySelector('.lamp-target').textContent`)
        .then((t) => t.slice(0, 1)),
      '4',
      'cursor on lamp 4',
    );
    assertEquals(
      await lampColumns(),
      ['2', 'hue:2', 'saturation:2', 'brightness:2'],
      'lamp 4 belongs to column 2',
    );
    // The edited lamp's readouts take the accent, the other column's do not.
    const colors = await page.evaluate<string[]>(
      `[1, 2].map(part => getComputedStyle(${card}.querySelector('input[data-field=hue][data-part="' + part + '"]').closest('.slider-row').querySelector('.slider-value')).color)`,
    );
    assert(colors[0] !== colors[1], 'only the lamp column is accented');
  },
  partsTest,
);
