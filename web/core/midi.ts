// Controls show MIDI positions 0–127; the API keeps native units (hue 0–360, the others 0–100).
import type { NumericField } from "./types.ts";

export const MIDI_MAX = 127;
// 128 hue steps, so 127 is 357.1875° and never repeats red.
export const HUE_STEP = 360 / 128;

export function toMidi(field: NumericField, value: number): number {
  const position = field === "hue" ? value / HUE_STEP : value * MIDI_MAX / 100;
  return Math.max(0, Math.min(MIDI_MAX, position));
}

export function fromMidi(field: NumericField, position: number): number {
  return field === "hue" ? position * HUE_STEP : position * 100 / MIDI_MAX;
}
