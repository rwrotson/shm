// Bar scales: 8px square bars with 3px gaps, an integer number of bars per track. Zone ticks
// (effect boundaries) sit in the middle pixel of a gap. No DOM access here, so tests can import it.
// styles/tokens.css holds the same sizes as --bar and --bar-gap (checked by tests/unit/core/scale.test.ts).

export const SCALE_BAR_SIZE = 8;
export const SCALE_BAR_GAP = 3;
export const SCALE_PITCH = SCALE_BAR_SIZE + SCALE_BAR_GAP;

// Index of the equal zone (of `count` over positions 0…max) that holds `position`.
export const zoneIndexAt = (position: number, count: number, max = 127): number =>
  Math.min(count - 1, Math.floor((position * count) / (max + 1)));

// First position of every zone after the first.
export const zoneBoundaries = (count: number, max = 127): number[] =>
  Array.from({ length: count - 1 }, (_, i) => Math.ceil(((i + 1) * (max + 1)) / count));

export const trackWidth = (barCount: number): number => barCount * SCALE_PITCH - SCALE_BAR_GAP;

// Left edge (px from the track start) of a 1px tick for every boundary: the middle pixel of the gap
// nearest to where the boundary falls on the fill, each tick in its own gap, in order.
export function gapTickLefts(boundaries: readonly number[], barCount: number, max = 127): number[] {
  const gaps = barCount - 1;
  if (boundaries.length > gaps) {
    throw new Error(
      `${boundaries.length} zone ticks need ${boundaries.length} gaps; a ${barCount}-bar scale has ${gaps}`,
    );
  }
  const width = trackWidth(barCount);
  // Gap k (1…gaps) covers [k·pitch − gap, k·pitch); its centre is k·pitch − gap/2.
  const nearest = boundaries.map((boundary) =>
    Math.min(
      gaps,
      Math.max(1, Math.round(((boundary / max) * width + SCALE_BAR_GAP / 2) / SCALE_PITCH)),
    ),
  );
  for (let i = 1; i < nearest.length; i++) nearest[i] = Math.max(nearest[i], nearest[i - 1] + 1);
  if (nearest.length) nearest[nearest.length - 1] = Math.min(nearest[nearest.length - 1], gaps);
  for (let i = nearest.length - 2; i >= 0; i--)
    nearest[i] = Math.min(nearest[i], nearest[i + 1] - 1);
  return nearest.map((k) => k * SCALE_PITCH - SCALE_BAR_GAP + Math.floor(SCALE_BAR_GAP / 2));
}

// Position at the centre of zone `index` of `count` equal zones.
export const zoneCenter = (index: number, count: number, max = 127): number =>
  Math.round(((index + 0.5) * (max + 1)) / count - 0.5);

// The bars of each of `count` equal zones on a `barCount`-bar track, split at the gap ticks
// (gapTickLefts): [start, end) in px from the track start, start on a bar, end after a bar.
export function zoneSegments(
  count: number,
  barCount: number,
  max = 127,
): { start: number; end: number }[] {
  const gaps = gapTickLefts(zoneBoundaries(count, max), barCount, max).map(
    (left) => (left + SCALE_BAR_GAP - Math.floor(SCALE_BAR_GAP / 2)) / SCALE_PITCH,
  );
  const width = trackWidth(barCount);
  return Array.from({ length: count }, (_, i) => ({
    start: i === 0 ? 0 : gaps[i - 1] * SCALE_PITCH,
    end: i === count - 1 ? width : gaps[i] * SCALE_PITCH - SCALE_BAR_GAP,
  }));
}

// CTRL columns (the parts of a scene) side by side in `width` px: every column is a whole-bar track
// of the same `bars` (each scale looks like a single one), the gaps between them whole pixels, at
// least PART_GAP_MIN and equal; the pixels left over after whole bars go to the gaps. At least
// PART_MIN_BARS bars, so the five effect ticks (they need four gaps) always have their own gap:
// from 268 px of card content (320 px viewport, the narrowest supported) three columns get 8 bars.
export const PART_GAP_MIN = 6;
export const PART_MIN_BARS = 5;

export function partColumns(width: number, count: number): { bars: number; gap: number } {
  const fit = Math.floor(
    (width - (count - 1) * PART_GAP_MIN + count * SCALE_BAR_GAP) / (count * SCALE_PITCH),
  );
  const bars = Math.max(PART_MIN_BARS, fit);
  const gap =
    count > 1
      ? Math.max(PART_GAP_MIN, Math.floor((width - count * trackWidth(bars)) / (count - 1)))
      : 0;
  return { bars, gap };
}
