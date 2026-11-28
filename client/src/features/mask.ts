// MASK: a fader over the lamps of a Zigbee scene, its scale split into one zone per lamp at the gap
// ticks; lit lamps' bars in the scene's fill colour. Enter toggles the lamp under the fader.
import { MIDI_MAX } from '../core/midi.ts';
import { zoneIndexAt, zoneSegments } from '../core/scale.ts';
import type { SceneId, SceneState } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { changeScene, store } from '../state/store.ts';

// Unlit and disabled lamps: the bar colours of styles/tokens.css, read once.
let barColors: { off: string; disabled: string } | null = null;
function maskColors(): { off: string; disabled: string } {
  if (barColors) return barColors;
  const root = getComputedStyle(document.documentElement);
  const colors = {
    off: root.getPropertyValue('--bar-off').trim(),
    disabled: root.getPropertyValue('--bar-disabled').trim(),
  };
  // Not cached until the stylesheet has loaded.
  if (colors.off && colors.disabled) barColors = colors;
  return colors;
}

// Numbers of the lit lamps, 1-based, in device order.
export const litLamps = (state: SceneState): number[] =>
  state.devices.flatMap((device, i) =>
    state.active.includes(device) && !state.disabled.includes(device) ? [i + 1] : [],
  );
export const lampList = (numbers: number[]): string =>
  numbers.length ? numbers.join('·') : 'NONE';

// The scene's fill colour (accent on, white off) on the bars of lit lamps, --bar-off on the others; zones split at the gap ticks.
export function paintMask(row: HTMLElement, state: SceneState): void {
  const bars = Number(row.dataset.bars);
  if (!bars) return;
  const { off, disabled } = maskColors();
  const stops = zoneSegments(state.devices.length, bars, MIDI_MAX).map(({ start, end }, i) => {
    const device = state.devices[i];
    // Disabled lamps (CONF) are darker than masked ones.
    const color = state.disabled.includes(device)
      ? disabled
      : state.active.includes(device)
        ? 'var(--scale-on)'
        : off;
    return `${color} ${start}px ${end}px`;
  });
  row.style.setProperty('--mask-fill', `linear-gradient(to right, ${stops.join(', ')})`);
}

// Scale observer hook: MASK repaints its zones for the new bar count.
export function repaintMaskBars(row: HTMLElement, barCount: number): void {
  if (!row.classList.contains('slider-mask') || !store.states) return;
  row.dataset.bars = String(barCount);
  paintMask(row, store.states[row.closest<HTMLElement>('.scene-card')!.dataset.scene!]);
}

export function toggleLamp(id: SceneId, position: number): void {
  if (!store.states) return;
  const state = store.states[id];
  const device = state.devices[zoneIndexAt(position, state.devices.length, MIDI_MAX)];
  if (state.disabled.includes(device)) {
    notify(`LAMP ${state.devices.indexOf(device) + 1} IS DISABLED IN CONF`);
    return;
  }
  const active = state.active.includes(device)
    ? state.active.filter((lit) => lit !== device)
    : [...state.active, device];
  changeScene(id, { active: state.devices.filter((lit) => active.includes(lit)) });
}
