// Pixel test for the bottom of each scene card, a section under a 1px --line-strong line like the header's:
// five tabs CTRL SAVE LOAD CONF TIME as separate boxes like the scene number (20px, 1px frame, caps 4px
// inside), spread across the card content with whole-pixel gaps of at least 3px, the active one filled with
// the accent; under them, at the right, the scene status (dot, text).
import { assert, assertEquals } from '../support/assert.ts';
import { eachPanel } from '../support/fixtures.ts';
import type { Panel } from '../support/panel.ts';
import { type Box, distance, type Rgb } from '../support/pixels.ts';

const VIEWPORTS = [1493, 1440, 1001, 390];
const SCALES = [1, 2];
const TABS = ['CTRL', 'SAVE', 'LOAD', 'CONF', 'TIME'];
type Tab = { text: string; box: Box; label: Box; pressed: boolean; border: Rgb; color: Rgb };
type Foot = {
  zone: string;
  content: { left: number; right: number };
  foot: Box;
  line: { width: number; color: Rgb };
  header: { width: number; color: Rgb };
  nav: Box;
  tabs: Tab[];
  status: Box;
  muted: Rgb;
  frame: Rgb;
  accent: Rgb;
};

// Runs in the page.
function measureFeet(): Foot[] {
  const hex = (name: string) =>
    getComputedStyle(document.documentElement)
      .getPropertyValue(name)
      .trim()
      .match(/[0-9a-f]{2}/gi)!
      .map((part) => parseInt(part, 16)) as Rgb;
  return [...document.querySelectorAll<HTMLElement>('.scene-card')].map((card) => {
    const outer = pageBox(card),
      style = getComputedStyle(card);
    const foot = card.querySelector<HTMLElement>('.card-foot')!,
      top = card.querySelector<HTMLElement>('.card-top')!;
    return {
      zone: card.dataset.scene!,
      content: {
        left: outer.left + parseFloat(style.borderLeftWidth) + parseFloat(style.paddingLeft),
        right: outer.right - parseFloat(style.borderRightWidth) - parseFloat(style.paddingRight),
      },
      foot: pageBox(foot),
      line: {
        width: parseFloat(getComputedStyle(foot).borderTopWidth),
        color: pageRgb(getComputedStyle(foot).borderTopColor),
      },
      header: {
        width: parseFloat(getComputedStyle(top).borderBottomWidth),
        color: pageRgb(getComputedStyle(top).borderBottomColor),
      },
      nav: pageBox(card.querySelector('.scene-tabs')!),
      tabs: [...card.querySelectorAll<HTMLElement>('.scene-tab')].map((tab) => ({
        text: tab.textContent,
        box: pageBox(tab),
        label: pageBox(tab.querySelector('.pixel-label')!),
        pressed: tab.getAttribute('aria-pressed') === 'true',
        border: pageRgb(getComputedStyle(tab).borderTopColor),
        color: pageRgb(getComputedStyle(tab).color),
      })),
      status: pageBox(card.querySelector('.scene-status')!),
      muted: hex('--muted'),
      frame: hex('--line-strong'),
      accent: hex('--accent'),
    };
  });
}

async function checkFeet(page: Panel, active: string): Promise<void> {
  await page.evaluate(`document.activeElement?.blur?.()`);
  await page.frame();
  const feet = await page.call(measureFeet);
  assertEquals(feet.length, 5);
  const dpr = page.dpr;
  const height = await page.scrollHeight();
  const shot = await page.screenshot({ top: 0, left: 0, right: page.width, bottom: height });
  for (const foot of feet) {
    const name = `${page.width}px @${dpr}x ${foot.zone}`;
    // The section line: the header's 1px --line-strong, across the content only.
    assertEquals(
      [foot.foot.left, foot.foot.right],
      [foot.content.left, foot.content.right],
      `${name}: foot spans the content`,
    );
    assertEquals(
      [foot.line.width, foot.line.color],
      [foot.header.width, foot.header.color],
      `${name}: section line like the header's`,
    );
    assertEquals(
      foot.tabs.map((tab) => tab.text),
      TABS,
      `${name}: tabs`,
    );
    assertEquals(
      foot.tabs[0].box.left,
      foot.content.left,
      `${name}: first tab at the content edge`,
    );
    assertEquals(
      foot.tabs.at(-1)!.box.right,
      foot.content.right,
      `${name}: last tab at the content edge`,
    );
    for (const [i, tab] of foot.tabs.entries()) {
      const where = `${name} ${tab.text}`;
      assert(
        [tab.box.left, tab.box.right, tab.box.top, tab.label.left, tab.label.top].every(
          Number.isInteger,
        ),
        `${where}: not on whole pixels`,
      );
      assertEquals(tab.box.bottom - tab.box.top, 20, `${where}: height`);
      // Caps 4px from the frame on every side (2px padding + the glyphs' own 2px), like the scene number.
      assertEquals(
        [
          tab.label.top - tab.box.top,
          tab.label.left - tab.box.left,
          tab.box.right - tab.label.right,
        ],
        [5, 3, 3],
        `${where}: caps inset`,
      );
      if (i > 0) assert(tab.box.left - foot.tabs[i - 1].box.right >= 3, `${where}: gap under 3px`);
      assertEquals(tab.pressed, tab.text === active, `${where}: pressed`);
      // The active box is filled with the accent; the others are framed in --line-strong with muted caps.
      const pixel = shot.rgb(shot.x(tab.box.left + 2), shot.y(tab.box.top + 2));
      if (tab.pressed)
        assert(
          distance(pixel, foot.accent) <= 8,
          `${where}: active box is ${pixel}, expected the accent`,
        );
      else {
        assert(distance(pixel, foot.accent) > 60, `${where}: inactive box is filled`);
        assertEquals(
          [tab.border, tab.color],
          [foot.frame, foot.muted],
          `${where}: colours of an off scene number`,
        );
      }
    }
    // Status: under the tabs, at the right content edge.
    assert(foot.status.top >= foot.nav.bottom + 4, `${name}: status under the tabs`);
    assertEquals(foot.status.right, foot.content.right, `${name}: status at the right`);
  }
}

eachPanel(
  'card foot: a section line, five scene-number-style tab boxes across the content, the status at the right',
  VIEWPORTS,
  SCALES,
  async (page) => {
    await checkFeet(page, 'CTRL');
    await page.evaluate(
      `document.querySelectorAll('.scene-tab[data-screen="time"]').forEach(tab => tab.click())`,
    );
    await checkFeet(page, 'TIME');
    await page.evaluate(
      `document.querySelectorAll('.scene-tab[data-screen="ctrl"]').forEach(tab => tab.click())`,
    );
  },
);

// PSU and LOG labels share the scene number's frame: 20px tall on whole pixels, caps 4px from the
// frame on every side, a 1px --line-strong border and the muted label colour.
type BusLabel = {
  box: Box;
  text: Box;
  border: string;
  color: string;
  number: { border: string; color: string };
};

// Runs in the page: the PSU and LOG labels and the style of an unlit scene number.
function measureBusLabels(): BusLabel[] {
  const index = getComputedStyle(
    document.querySelector('.scene-number[aria-pressed=false]') ??
      document.querySelector('.scene-number')!,
  );
  return [...document.querySelectorAll('.bus .bus-label')].map((label) => ({
    box: pageBox(label),
    text: pageBox(label.querySelector('.pixel-label')!),
    border: getComputedStyle(label).borderTopColor,
    color: getComputedStyle(label).color,
    number: { border: index.borderTopColor, color: index.color },
  }));
}

eachPanel('PSU and LOG labels in the scene-number style', VIEWPORTS, [1], async (page) => {
  const labels = await page.call(measureBusLabels);
  assertEquals(labels.length, 2, 'PSU and LOG');
  for (const [i, label] of labels.entries()) {
    const name = `${page.width}px ${['PSU', 'LOG'][i]}`;
    assert([label.box.top, label.box.left].every(Number.isInteger), `${name}: not on whole pixels`);
    assertEquals(label.box.bottom - label.box.top, 20, `${name}: height`);
    assertEquals(
      [
        label.text.top - label.box.top,
        label.text.left - label.box.left,
        label.box.right - label.text.right,
      ],
      [5, 3, 3],
      `${name}: caps inset (ink 4px from the frame)`,
    );
    assertEquals(
      [label.border, label.color],
      [label.number.border, label.number.color],
      `${name}: colours of an off scene number`,
    );
  }
});
