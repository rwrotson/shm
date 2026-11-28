// Whole-pixel geometry: 2× Silkscreen labels stay crisp only when they start on a whole pixel.
import { onResize } from './resize.ts';

// Grid columns of whole-pixel widths; the column count comes from the --columns custom property.
export function observeWholeColumns(grid: HTMLElement): void {
  onResize(grid, () => {
    const columns = Number(getComputedStyle(grid).getPropertyValue('--columns')) || 1;
    const width = Math.floor(grid.clientWidth);
    const base = Math.floor(width / columns);
    const extra = width - base * columns;
    grid.style.gridTemplateColumns = Array.from(
      { length: columns },
      (_, i) => `${base + (i < extra ? 1 : 0)}px`,
    ).join(' ');
  });
}

// A title that does not fit first loses tracking in whole pixels, so its glyphs stay on whole
// pixels, down to one font pixel at 32px (gaps 8px → 4px); only then does CSS cut it with an ellipsis.
const MAX_TITLE_SQUEEZE = 4;
export function fitTitle(label: HTMLElement): void {
  for (let squeeze = 0; squeeze <= MAX_TITLE_SQUEEZE; squeeze++) {
    label.style.setProperty('--title-tracking', `${-squeeze}px`);
    if (label.scrollWidth <= label.clientWidth) return;
  }
}

// Refits the title (an h2 pixel label inside `container`) whenever the container resizes.
export const observeTitle = (container: HTMLElement): void =>
  onResize(container, () => fitTitle(container.querySelector<HTMLElement>('h2 .pixel-label')!));
