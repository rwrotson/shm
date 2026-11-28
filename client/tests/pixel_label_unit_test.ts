// Unit tests for web/ui/pixel-label.ts: bitmap geometry and the label markup, without a browser.
import { assert, assertEquals } from "./assert.ts";
import { advances, checkMarkGlyph, inkWidth, MARK_HEIGHT, markGlyphs, markPath, MIN_STROKE, pixelText } from "../src/ui/pixel-label.ts";

// Shortcut characters used by the panel: KEYS, parameters and MASK (web/features/parameters.ts) and scene numbers.
const SHORTCUTS = ["K", "H", "S", "B", "E", "V", "M", "1", "2", "3", "4", "5"];

Deno.test("every shortcut character has a marked glyph", () => {
  for (const character of SHORTCUTS) assert(markGlyphs[character], `missing marked glyph for ${character}`);
});

Deno.test("marked glyphs: 8 rows, centred two pixels inside the normal glyph's ink", () => {
  for (const [character, rows] of Object.entries(markGlyphs)) {
    assertEquals(rows.length, MARK_HEIGHT, `${character} rows`);
    for (const row of rows) assertEquals(row.length, inkWidth(character) - 2, `${character} width`);
    // Advance minus bitmap width is even, so the bitmap centres on whole pixels.
    assertEquals((advances[character] - rows[0].length) % 2, 0, `${character} centring`);
    assert(rows[0].includes("#"), `${character} must start at the cap top`);
    assert(rows.at(-1)!.includes("#"), `${character} must reach its last row`);
  }
});

Deno.test("marked glyphs never draw strokes thinner than the normal 2px strokes", () => {
  for (const [character, rows] of Object.entries(markGlyphs)) {
    rows.forEach((row, y) =>
      [...row].forEach((pixel, x) => {
        if (pixel !== "#") return;
        const run = (dx: number, dy: number) => {
          let length = 1;
          for (const sign of [-1, 1]) for (let i = 1; rows[y + sign * i * dy]?.[x + sign * i * dx] === "#"; i++) length++;
          return length;
        };
        assert(run(1, 0) >= MIN_STROKE && run(0, 1) >= MIN_STROKE, `${character} has a thin stroke at ${x},${y}`);
      })
    );
  }
});

Deno.test("checkMarkGlyph rejects unknown characters", () => {
  let error = "";
  try {
    checkMarkGlyph("Q");
  } catch (caught) {
    error = (caught as Error).message;
  }
  assertEquals(error, "No marked glyph for Q");
});

Deno.test("markPath draws exactly the bitmap's pixels", () => {
  for (const [character, rows] of Object.entries(markGlyphs)) {
    const drawn = new Set<string>();
    for (const [, x, y, width] of markPath(character).matchAll(/M(\d+) (\d+)h(\d+)v1h-\d+z/g)) {
      for (let i = 0; i < Number(width); i++) drawn.add(`${Number(x) + i},${y}`);
    }
    const expected = new Set(rows.flatMap((row, y) => [...row].flatMap((pixel, x) => pixel === "#" ? [`${x},${y}`] : [])));
    assertEquals([...drawn].sort(), [...expected].sort(), `${character} path`);
  }
});

Deno.test("pixelText marks one character and keeps the rest as text", () => {
  assertEquals(pixelText("ON"), '<span class="pixel-label">ON</span>');
  const html = pixelText("KEYS", 0);
  assert(
    html.startsWith(
      '<span class="pixel-label"><span class="pixel-key" data-key="K"><span class="pixel-key-char">K</span><svg class="pixel-mark" width="6" height="8"',
    ),
    html,
  );
  assert(html.endsWith("</svg></span>EYS</span>"), html);
  assertEquals(pixelText("A<B"), '<span class="pixel-label">A&lt;B</span>');
  let error = "";
  try {
    pixelText("KEYS", 9);
  } catch (caught) {
    error = (caught as Error).message;
  }
  assertEquals(error, "No character 9 in KEYS");
});
