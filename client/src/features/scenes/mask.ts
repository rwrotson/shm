// MASK: a fader over the lamps of a Zigbee scene, its scale split into one zone per lamp at the gap
// ticks; lit lamps' bars in the scene's fill colour. Enter toggles the lamp under the fader.
import { sceneHex } from '../../core/color.ts';
import { hasOwnValues, lampValues, withoutLamp } from '../../core/lamps.ts';
import { MIDI_MAX } from '../../core/midi.ts';
import { partOfDevice } from '../../core/parts.ts';
import { zoneCenter, zoneIndexAt, zoneSegments } from '../../core/scale.ts';
import type { SceneId, SceneState } from '../../core/types.ts';
import { notify } from '../../ui/toast.ts';
import {
  type CardState,
  cardState,
  changeScene,
  isDynamic,
  scenes,
  store,
  touchScene,
} from '../../state/store.ts';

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

// The MASK cursor's position (the first lamp's zone until moved) and the lamp under it.
export const maskPosition = (state: SceneState, card: CardState): number =>
  card.positions.mask ?? zoneCenter(0, state.devices.length, MIDI_MAX);
export const cursorLamp = (state: SceneState, card: CardState): string =>
  state.devices[zoneIndexAt(maskPosition(state, card), state.devices.length, MIDI_MAX)];
// The lamp whose own values HUE, SATURATION and BRIGHTNESS edit, or null for the whole scene.
export const editedLamp = (state: SceneState, card: CardState): string | null =>
  card.lampMode ? cursorLamp(state, card) : null;

// The scene's fill colour (accent on, white off) on the bars of lit lamps, a lit lamp with its own
// values in its colour, --bar-off on the others; zones split at the gap ticks.
export function maskStops(
  state: SceneState,
  subscenes: readonly (readonly string[])[],
  bars: number,
  off: string,
  disabled: string,
): string[] {
  return zoneSegments(state.devices.length, bars, MIDI_MAX).map(({ start, end }, i) => {
    const device = state.devices[i];
    // Disabled lamps (CONF) are darker than masked ones.
    let color = off;
    if (state.disabled.includes(device)) color = disabled;
    else if (state.active.includes(device)) {
      if (hasOwnValues(state.lamps, device)) {
        const { hue, saturation } = lampValues(state, device, partOfDevice(subscenes, device));
        color = sceneHex(true, hue, saturation);
      } else color = 'var(--scale-on)';
    }
    return `${color} ${start}px ${end}px`;
  });
}

export function paintMask(row: HTMLElement, id: SceneId, state: SceneState): void {
  const bars = Number(row.dataset.bars);
  if (!bars) return;
  const { off, disabled } = maskColors();
  const stops = maskStops(state, scenes.get(id)!.subscenes, bars, off, disabled);
  row.style.setProperty('--mask-fill', `linear-gradient(to right, ${stops.join(', ')})`);
}

// Scale observer hook: MASK repaints its zones for the new bar count.
export function repaintMaskBars(row: HTMLElement, barCount: number): void {
  if (!row.classList.contains('slider-mask') || !store.states) return;
  row.dataset.bars = String(barCount);
  const id = row.closest<HTMLElement>('.scene-card')!.dataset.scene!;
  paintMask(row, id, store.states[id]);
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

// L: LAMP mode on and off. Strip scenes have no lamps.
export function toggleLampMode(id: SceneId): void {
  if (isDynamic(id)) return;
  const card = cardState(id);
  card.lampMode = !card.lampMode;
  touchScene(id);
}

export function leaveLampMode(id: SceneId): boolean {
  const card = cardState(id);
  if (!card.lampMode) return false;
  card.lampMode = false;
  touchScene(id);
  return true;
}

// Delete in LAMP mode: the lamp under the cursor follows the scene again.
export function resetLamp(id: SceneId): void {
  if (!store.states) return;
  const state = store.states[id];
  const device = cursorLamp(state, cardState(id));
  if (hasOwnValues(state.lamps, device))
    changeScene(id, { lamps: withoutLamp(state.lamps, device) });
}
