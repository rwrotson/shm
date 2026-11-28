// Bar scales hold an integer number of full 8px bars: on every resize the row gets --track-width and
// --track-rest (readouts end at the last full bar) and its zone ticks move to the middle of a gap.
import { gapTickLefts, SCALE_BAR_GAP, SCALE_PITCH, trackWidth } from '../core/scale.ts';
import { onResize, relayout } from './resize.ts';

type BarsHook = (row: HTMLElement, barCount: number) => void;
const hooks: BarsHook[] = [];

// Called after a row's scale is laid out (MASK repaints its lamp zones).
export const onScaleBars = (hook: BarsHook): void => {
  hooks.push(hook);
};

function layoutScale(row: HTMLElement, width: number): void {
  const barCount = Math.max(1, Math.floor((width + SCALE_BAR_GAP) / SCALE_PITCH));
  const track = trackWidth(barCount);
  row.style.setProperty('--track-width', `${track}px`);
  // Readouts end at the last full bar, not at the row edge.
  row.style.setProperty('--track-rest', `${width - track}px`);
  // Scale ticks (effect zones, PSU limits) sit in the middle of the gap nearest to their value.
  const ticks = [...row.querySelectorAll<HTMLElement>('[data-boundary]')];
  if (ticks.length) {
    const max = Number(ticks[0].closest<HTMLElement>('[data-scale-max]')!.dataset.scaleMax);
    const lefts = gapTickLefts(
      ticks.map((tick) => Number(tick.dataset.boundary)),
      barCount,
      max,
    );
    ticks.forEach((tick, i) => (tick.style.left = `${lefts[i]}px`));
  }
  for (const hook of hooks) hook(row, barCount);
}

export const observeScale = (row: HTMLElement): void =>
  onResize(row, (entry) => layoutScale(row, entry.contentRect.width));
// Lays out a row again after its ticks changed.
export const relayoutScale = (row: HTMLElement): void => relayout(row);
export const observeScales = (element: ParentNode): void =>
  element.querySelectorAll<HTMLElement>('.slider-row').forEach(observeScale);
