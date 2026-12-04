// src/ui/pixel-label.ts: bitmap geometry and the label markup, without a browser.
import { expect, it } from 'vitest';

import {
  advances,
  checkMarkGlyph,
  inkWidth,
  MARK_HEIGHT,
  markGlyphs,
  markPath,
  MIN_STROKE,
  pixelText,
} from '../../../src/ui/pixel-label.ts';

// Shortcut characters used by the panel: KEYS, parameters and MASK (src/features/parameters.ts) and scene numbers.
const SHORTCUTS = ['K', 'H', 'S', 'B', 'E', 'V', 'M', 'N', '1', '2', '3', '4', '5'];

it('has a marked glyph for every shortcut character', () => {
  for (const character of SHORTCUTS) {
    expect(markGlyphs[character], `missing marked glyph for ${character}`).toBeTruthy();
  }
});

it("draws marked glyphs in 8 rows, centred two pixels inside the normal glyph's ink", () => {
  for (const [character, rows] of Object.entries(markGlyphs)) {
    expect(rows.length, `${character} rows`).toBe(MARK_HEIGHT);
    for (const row of rows) expect(row.length, `${character} width`).toBe(inkWidth(character) - 2);
    const width = rows[0]?.length ?? NaN;
    // Advance minus bitmap width is even, so the bitmap centres on whole pixels.
    expect(((advances[character] ?? NaN) - width) % 2, `${character} centring`).toBe(0);
    expect(rows[0], `${character} must start at the cap top`).toContain('#');
    expect(rows.at(-1), `${character} must reach its last row`).toContain('#');
  }
});

it('never draws marked strokes thinner than the normal 2px strokes', () => {
  for (const [character, rows] of Object.entries(markGlyphs)) {
    rows.forEach((row, y) => {
      [...row].forEach((pixel, x) => {
        if (pixel !== '#') return;
        const run = (dx: number, dy: number) => {
          let length = 1;
          for (const sign of [-1, 1]) {
            for (let i = 1; rows[y + sign * i * dy]?.[x + sign * i * dx] === '#'; i++) length++;
          }
          return length;
        };
        expect(
          run(1, 0) >= MIN_STROKE && run(0, 1) >= MIN_STROKE,
          `${character} has a thin stroke at ${String(x)},${String(y)}`,
        ).toBe(true);
      });
    });
  }
});

it('rejects unknown characters in checkMarkGlyph', () => {
  expect(() => {
    checkMarkGlyph('Q');
  }).toThrow(new Error('No marked glyph for Q'));
});

it("draws exactly the bitmap's pixels in markPath", () => {
  for (const [character, rows] of Object.entries(markGlyphs)) {
    const drawn = new Set<string>();
    for (const [, x, y, width] of markPath(character).matchAll(/M(\d+) (\d+)h(\d+)v1h-\d+z/g)) {
      for (let i = 0; i < Number(width); i++) drawn.add(`${String(Number(x) + i)},${String(y)}`);
    }
    const expected = new Set(
      rows.flatMap((row, y) =>
        [...row].flatMap((pixel, x) => (pixel === '#' ? [`${String(x)},${String(y)}`] : [])),
      ),
    );
    expect([...drawn].sort(), `${character} path`).toEqual([...expected].sort());
  }
});

it('marks one character in pixelText and keeps the rest as text', () => {
  expect(pixelText('ON')).toBe('<span class="pixel-label">ON</span>');
  const html = pixelText('KEYS', 0);
  expect(html).toMatch(
    /^<span class="pixel-label"><span class="pixel-key" data-key="K"><span class="pixel-key-char">K<\/span><svg class="pixel-mark" width="6" height="8"/,
  );
  expect(html).toMatch(/<\/svg><\/span>EYS<\/span>$/);
  expect(pixelText('A<B')).toBe('<span class="pixel-label">A&lt;B</span>');
  expect(() => pixelText('KEYS', 9)).toThrow(new Error('No character 9 in KEYS'));
});
