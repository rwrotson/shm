// Pixel labels: Silkscreen 16px text (10px caps, exactly 2× the font grid) with an optional
// marked shortcut character. The marked character keeps the advance of the normal glyph and
// shows a smaller 8px bitmap, a 1px gap and a 1px underline under the normal glyph's ink. The
// whole mark sits MARK_DROP px below the cap top, so the underline is 1px under the caps.
// No DOM access here, so tests can import it directly.
import { escapeHtml } from './html.ts';

export const CAP_HEIGHT = 10;
export const MARK_HEIGHT = 8;
// The mark (bitmap, gap, underline) is lowered this far below the cap top (ui/pixel-label.css: .pixel-mark, .pixel-key::after).
export const MARK_DROP = 1;
// Every Silkscreen glyph at 16px has 2px of empty space on each side of its ink.
export const SIDE_BEARING = 2;

// Advance widths of Silkscreen at 16px (measured; checked against the font by the browser test).
export const advances: Readonly<Record<string, number>> = {
  A: 12,
  B: 12,
  C: 12,
  D: 12,
  E: 10,
  F: 10,
  G: 12,
  H: 12,
  I: 6,
  J: 12,
  K: 12,
  L: 10,
  M: 14,
  N: 14,
  O: 12,
  P: 12,
  Q: 12,
  R: 12,
  S: 12,
  T: 10,
  U: 12,
  V: 14,
  W: 14,
  X: 14,
  Y: 14,
  Z: 10,
  '0': 12,
  '1': 10,
  '2': 12,
  '3': 12,
  '4': 12,
  '5': 12,
  '6': 12,
  '7': 12,
  '8': 12,
  '9': 12,
};

export const inkWidth = (character: string): number => advances[character] - 2 * SIDE_BEARING;

// Marked glyphs: 8 rows, two pixels narrower than the normal glyph's ink so they sit centred
// over the underline with one free pixel on each side. Strokes are never thinner than the 2px
// strokes of the normal 2× letters (thicker is allowed); counters may be 1px.
export const MIN_STROKE = 2;
export const markGlyphs: Readonly<Record<string, readonly string[]>> = {
  B: ['#####.', '######', '##..##', '#####.', '######', '##..##', '######', '#####.'],
  E: ['####', '####', '##..', '####', '####', '##..', '####', '####'],
  H: ['##..##', '##..##', '##..##', '######', '######', '##..##', '##..##', '##..##'],
  K: ['##..##', '##..##', '##.##.', '####..', '####..', '##.##.', '##..##', '##..##'],
  L: ['##..', '##..', '##..', '##..', '##..', '##..', '####', '####'],
  M: [
    '##....##',
    '###..###',
    '########',
    '##.##.##',
    '##....##',
    '##....##',
    '##....##',
    '##....##',
  ],
  N: [
    '##....##',
    '###...##',
    '####..##',
    '##.##.##',
    '##..####',
    '##...###',
    '##....##',
    '##....##',
  ],
  S: ['.#####', '######', '##....', '#####.', '.#####', '....##', '######', '#####.'],
  V: [
    '##....##',
    '##....##',
    '##....##',
    '.##..##.',
    '.##..##.',
    '..####..',
    '..####..',
    '...##...',
  ],
  '0': ['.####.', '######', '##..##', '##..##', '##..##', '##..##', '######', '.####.'],
  '1': ['.##.', '###.', '###.', '.##.', '.##.', '.##.', '####', '####'],
  '2': ['#####.', '######', '....##', '.#####', '######', '##....', '######', '######'],
  '3': ['#####.', '######', '....##', '.#####', '.#####', '....##', '######', '#####.'],
  '4': ['##..##', '##..##', '##..##', '######', '######', '....##', '....##', '....##'],
  '5': ['######', '######', '##....', '#####.', '######', '....##', '######', '#####.'],
  '6': ['.#####', '######', '##....', '#####.', '######', '##..##', '######', '.####.'],
  '7': ['######', '######', '....##', '...##.', '..##..', '..##..', '..##..', '..##..'],
  '8': ['.####.', '######', '##..##', '.####.', '######', '##..##', '######', '.####.'],
  '9': ['.####.', '######', '##..##', '######', '.#####', '....##', '######', '#####.'],
};

// Length of the run of ink through (x, y) along one axis.
function runLength(rows: readonly string[], x: number, y: number, dx: number, dy: number): number {
  let length = 1;
  for (const sign of [-1, 1]) {
    for (let i = 1; rows[y + sign * i * dy]?.[x + sign * i * dx] === '#'; i++) length++;
  }
  return length;
}

export function checkMarkGlyph(character: string): readonly string[] {
  const rows = markGlyphs[character];
  if (!rows) throw new Error(`No marked glyph for ${character}`);
  if (!(character in advances)) throw new Error(`No Silkscreen advance for ${character}`);
  if (rows.length !== MARK_HEIGHT)
    throw new Error(`Marked glyph ${character} must have ${MARK_HEIGHT} rows`);
  const width = rows[0].length;
  if (rows.some((row) => row.length !== width || !/^[.#]+$/.test(row)))
    throw new Error(`Marked glyph ${character} rows differ`);
  if (width !== inkWidth(character) - 2)
    throw new Error(`Marked glyph ${character} must be ${inkWidth(character) - 2}px wide`);
  rows.forEach((row, y) =>
    [...row].forEach((pixel, x) => {
      if (
        pixel === '#' &&
        (runLength(rows, x, y, 1, 0) < MIN_STROKE || runLength(rows, x, y, 0, 1) < MIN_STROKE)
      ) {
        throw new Error(
          `Marked glyph ${character} has a stroke thinner than ${MIN_STROKE}px at ${x},${y}`,
        );
      }
    }),
  );
  return rows;
}

for (const character of Object.keys(markGlyphs)) checkMarkGlyph(character);

export function markPath(character: string): string {
  return checkMarkGlyph(character)
    .flatMap((row, y) =>
      [...row.matchAll(/#+/g)].map(
        (match) => `M${match.index} ${y}h${match[0].length}v1h-${match[0].length}z`,
      ),
    )
    .join('');
}

// The only way the panel renders Silkscreen labels: optional `mark` is the index of the shortcut character.
export function pixelText(text: string, mark?: number): string {
  if (mark === undefined) return `<span class="pixel-label">${escapeHtml(text)}</span>`;
  const character = text[mark];
  if (!character) throw new Error(`No character ${mark} in ${text}`);
  const width = checkMarkGlyph(character)[0].length;
  return (
    `<span class="pixel-label">${escapeHtml(text.slice(0, mark))}<span class="pixel-key" data-key="${escapeHtml(character)}">` +
    `<span class="pixel-key-char">${escapeHtml(character)}</span>` +
    `<svg class="pixel-mark" width="${width}" height="${MARK_HEIGHT}" viewBox="0 0 ${width} ${MARK_HEIGHT}" aria-hidden="true"><path d="${markPath(
      character,
    )}"/></svg>` +
    `</span>${escapeHtml(text.slice(mark + 1))}</span>`
  );
}
