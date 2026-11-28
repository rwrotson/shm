// Pixel test for the scene header: the 32px title's 20px caps fill exactly the rows of the 20px
// number box, and the number's 16px caps sit 4px inside its frame. The box is the power button: it is
// filled only while the scene is on, whether or not the scene is selected. Titles match an
// unconstrained copy of the same text, or of the kept prefix plus the Silkscreen ellipsis when
// the card is too narrow.
import { assert, assertEquals } from '../support/assert.ts';
import { eachPanel } from '../support/fixtures.ts';
import type { Panel } from '../support/panel.ts';
import { type Box, inked, type Rgb, type Shot, span } from '../support/pixels.ts';
import { MARK_DROP } from '../../src/ui/pixel-label.ts';

const VIEWPORTS = [1493, 1440, 1728, 2056, 1001, 390];
const SCALES = [1, 2];
const REFERENCE_OFFSET = 60;
const HEIGHT = 20;
// One font pixel of the 32px title: the most its tracking may tighten.
const MAX_SQUEEZE = 4;

type Header = {
  index: Box;
  number: Box;
  title: Box;
  text: string;
  truncated: boolean;
  tracking: number;
  looser: boolean;
  on: Rgb;
  off: Rgb;
};

// Runs in the page.
function measureHeaders(): Header[] {
  const accent = pageRgb(
    getComputedStyle(document.body)
      .getPropertyValue('--accent')
      .trim()
      .replace(
        /^#(..)(..)(..)$/,
        (_, r: string, g: string, b: string) =>
          `${parseInt(r, 16)},${parseInt(g, 16)},${parseInt(b, 16)}`,
      ),
  );
  return [...document.querySelectorAll<HTMLElement>('.scene-card')].map((card) => {
    const title = card.querySelector<HTMLElement>('h2 .pixel-label')!;
    const tracking = parseFloat(getComputedStyle(title).letterSpacing) || 0;
    // Would one pixel more tracking still fit? Checked with the same element, then restored.
    const before = title.style.letterSpacing;
    title.style.letterSpacing = `${tracking + 1}px`;
    const looser = title.scrollWidth <= title.clientWidth;
    title.style.letterSpacing = before;
    return {
      tracking,
      looser,
      index: pageBox(card.querySelector('.scene-number')!),
      number: pageBox(card.querySelector('.scene-number .pixel-label')!),
      title: pageBox(title),
      on: accent,
      off: pageRgb(getComputedStyle(document.querySelector('.scenes')!).backgroundColor),
      text: title.textContent,
      truncated: title.scrollWidth > title.clientWidth,
    };
  });
}

// Runs in the page: an unconstrained copy of every title, a whole number of pixels lower. A
// truncated title is copied as the longest prefix that fits beside the ellipsis, plus the ellipsis.
function placeReferences(offset: number): void {
  const context = document.createElement('canvas').getContext('2d')!;
  for (const title of document.querySelectorAll<HTMLElement>('.scene-card h2 .pixel-label')) {
    const rect = title.getBoundingClientRect();
    const copy = title.cloneNode(true) as HTMLElement;
    if (title.scrollWidth > title.clientWidth) {
      context.font = `${getComputedStyle(title).fontSize} Silkscreen`;
      context.letterSpacing = getComputedStyle(title).letterSpacing;
      const text = title.textContent,
        width = (value: string) => context.measureText(value).width;
      let kept = text.length;
      // Chrome reserves the ellipsis at its natural advance, without the squeezed tracking.
      const tracking = context.letterSpacing;
      context.letterSpacing = '0px';
      const ellipsis = width('\u2026');
      context.letterSpacing = tracking;
      while (kept > 0 && width(text.slice(0, kept)) + ellipsis > title.clientWidth) kept--;
      copy.textContent = text.slice(0, kept) + '\u2026';
    }
    copy.classList.add('glyph-reference');
    Object.assign(copy.style, {
      position: 'absolute',
      zIndex: '1000',
      boxSizing: 'content-box',
      padding: '10px 20px',
      overflow: 'visible',
      width: 'max-content',
      fontSize: getComputedStyle(title).fontSize,
      letterSpacing: getComputedStyle(title).letterSpacing,
      lineHeight: getComputedStyle(title).lineHeight,
      height: getComputedStyle(title).height,
      color: getComputedStyle(title).color,
      background: getComputedStyle(document.querySelector('.scenes')!).backgroundColor,
      left: `${rect.left + scrollX - 20}px`,
      top: `${rect.top + scrollY + offset - 10}px`,
    });
    document.body.append(copy);
  }
}

const device = (shot: Shot, box: Box): Box => ({
  top: shot.y(box.top),
  bottom: shot.y(box.bottom),
  left: shot.x(box.left),
  right: shot.x(box.right),
});

// `narrow` caps every header at 205px, so titles must squeeze and the longest ones end in an ellipsis.
async function checkHeaders(
  page: Panel,
  power: boolean,
  selected: boolean,
  narrow = false,
): Promise<void> {
  // Selected: every card marked selected and focus inside the first one (a slider); otherwise no focus at all.
  await page.evaluate(`(() => {
    document.querySelectorAll(".power").forEach(button => button.setAttribute("aria-pressed", ${power}));
    document.activeElement?.blur?.();
    document.querySelectorAll(".scene-card").forEach(card => card.classList.toggle("is-selected", ${selected}));
    document.querySelectorAll(".card-top").forEach(top => top.style.maxWidth = ${narrow} ? "205px" : "");
    if (${selected}) document.querySelector(".scene-card input[type=range]").focus({ preventScroll: true });
  })()`);
  await page.frame();
  await page.frame();
  const headers = await page.call(measureHeaders);
  if (narrow) {
    assert(
      headers.some((header) => header.truncated) &&
        headers.some((header) => !header.truncated && header.tracking < 0),
      `${page.width}px: the narrow headers must include squeezed and truncated titles`,
    );
  }
  assertEquals(headers.length, 5);
  const dpr = page.dpr;
  const height = await page.scrollHeight();
  const whole = { top: 0, left: 0, right: page.width, bottom: height + REFERENCE_OFFSET + 20 };
  const shot = await page.screenshot(whole);
  await page.call(placeReferences, REFERENCE_OFFSET);
  const reference = await page.screenshot(whole);
  await page.evaluate(
    `document.querySelectorAll(".glyph-reference").forEach(copy => copy.remove())`,
  );

  for (const [scene, header] of headers.entries()) {
    const label = `${page.width}px @${dpr}x ${power ? 'on' : 'off'}${selected ? ' selected' : ''}${narrow ? ' narrow' : ''} scene ${scene + 1}`;
    const { top, bottom } = header.index;
    assert(
      Number.isInteger(top) && Number.isInteger(bottom),
      `${label}: number box edges ${top}–${bottom} are not whole pixels`,
    );
    assertEquals(bottom - top, HEIGHT, `${label}: number box height`);
    assertEquals(
      [header.title.top, header.title.bottom],
      [top, bottom],
      `${label}: title caps box`,
    );
    assertEquals(
      [header.number.top, header.number.bottom],
      [top + 5, top + 15],
      `${label}: number caps box`,
    );

    // Tracking shrinks in whole pixels, at most one 24px font pixel, and only as far as needed;
    // a title is cut with an ellipsis only at the tightest tracking.
    assert(
      Number.isInteger(header.tracking) && header.tracking >= -MAX_SQUEEZE && header.tracking <= 0,
      `${label}: title tracking ${header.tracking}px must be a whole number of pixels in [-${MAX_SQUEEZE}, 0]`,
    );
    if (header.truncated)
      assertEquals(
        header.tracking,
        -MAX_SQUEEZE,
        `${label}: "${header.text}" is cut before its tracking is tightest`,
      );
    else if (header.tracking < 0)
      assert(
        !header.looser,
        `${label}: "${header.text}" would fit with ${header.tracking + 1}px tracking`,
      );

    const box = device(shot, header.index);
    const around = (region: Box): Box => ({
      ...region,
      top: box.top - 3 * dpr,
      bottom: box.bottom + 3 * dpr,
    });
    const card = shot.rgb(box.left - 2 * dpr, box.top - 2 * dpr);

    // Power, and only power, fills the box.
    const inside = (region: Box): Box => ({
      top: region.top + dpr,
      bottom: region.bottom - dpr,
      left: region.left + dpr,
      right: region.right - dpr,
    });
    const fill = shot.rgb(box.left + dpr, box.top + dpr);
    const expected = power ? header.on : header.off;
    assert(
      Math.max(...fill.map((value, i) => Math.abs(value - expected[i]))) <= 8,
      `${label}: number box fill ${fill}, expected ${expected}`,
    );

    // Box border and title caps: the same device rows.
    const leftBorder = around({ ...box, right: box.left + dpr });
    assertEquals(
      span(inked(shot, leftBorder, card, 'rows')),
      [box.top, box.bottom - 1],
      `${label}: number box rows`,
    );
    assertEquals(
      span(inked(shot, around(device(shot, header.title)), card, 'rows')),
      [box.top, box.bottom - 1],
      `${label}: title caps rows`,
    );

    // Number caps 4px inside the frame (1px border + 4px); the marked digit's underline MARK_DROP under them.
    const caps = [box.top + 5 * dpr, box.top + 15 * dpr - 1];
    assertEquals(
      span(inked(shot, inside(box), fill, 'rows')),
      [caps[0], caps[1] + MARK_DROP * dpr],
      `${label}: number caps rows`,
    );
    const [first, last] = span(inked(shot, inside(box), fill, 'columns'));
    assertEquals(
      first - (box.left + dpr),
      box.right - dpr - 1 - last,
      `${label}: number is not centred horizontally`,
    );

    // The title matches its unconstrained copy pixel for pixel.
    const title = around(device(shot, header.title));
    const shift = REFERENCE_OFFSET * dpr;
    for (let y = title.top; y < title.bottom; y++) {
      for (let x = title.left - dpr; x < title.right + dpr; x++) {
        const a = shot.rgb(x, y),
          b = reference.rgb(x, y + shift);
        assert(
          Math.max(...a.map((value, i) => Math.abs(value - b[i]))) <= 8,
          `${label}: title "${header.text}"${header.truncated ? ' (truncated)' : ''} differs from its unconstrained copy at ${x - title.left},${
            y - box.top
          } (${a} vs ${b})`,
        );
      }
    }
  }
}

eachPanel(
  'scene header: title caps fill the number box rows, the box shows power only',
  VIEWPORTS,
  SCALES,
  async (page) => {
    for (const power of [false, true])
      for (const selected of [false, true]) await checkHeaders(page, power, selected);
    await checkHeaders(page, true, false, true);
    await checkHeaders(page, true, false);
  },
);

type CardEdges = { box: Box; right: number; bottom: number; zones: Box; width: number };

// Runs in the page.
function measureCards(): CardEdges[] {
  const zones = document.querySelector<HTMLElement>('.scenes')!;
  const inner = pageBox(zones);
  const border = getComputedStyle(zones);
  inner.left += parseFloat(border.borderLeftWidth);
  inner.right -= parseFloat(border.borderRightWidth);
  inner.top += parseFloat(border.borderTopWidth);
  inner.bottom -= parseFloat(border.borderBottomWidth);
  return [...document.querySelectorAll<HTMLElement>('.scene-card')].map((card) => {
    const style = getComputedStyle(card);
    return {
      box: pageBox(card),
      right: parseFloat(style.borderRightWidth),
      bottom: parseFloat(style.borderBottomWidth),
      zones: inner,
      width: card.clientWidth,
    };
  });
}

// Every scene card has a 1px line on each side that is not the outer frame of the grid, none on the
// frame, and cards in one column have the same inner width (so their scales have the same bars).
eachPanel(
  'scene grid: every card edge inside the grid is a line, the frame edges are not doubled',
  VIEWPORTS,
  [1],
  async (page) => {
    const cards = await page.call(measureCards);
    assertEquals(cards.length, 5);
    for (const [i, card] of cards.entries()) {
      const name = `${page.width}px card ${i + 1}`;
      assertEquals(card.right, card.box.right < card.zones.right ? 1 : 0, `${name}: right border`);
      assertEquals(
        card.bottom,
        card.box.bottom < card.zones.bottom ? 1 : 0,
        `${name}: bottom border`,
      );
    }
    const columns = new Map<number, number[]>();
    for (const card of cards)
      columns.set(card.box.left, [...(columns.get(card.box.left) ?? []), card.width]);
    for (const [left, widths] of columns) {
      assert(
        widths.every((width) => width === widths[0]),
        `${page.width}px: cards in the column at ${left}px differ in width ${widths}`,
      );
    }
  },
);
