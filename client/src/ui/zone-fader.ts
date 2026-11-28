// Zone faders: a fader split into `count` equal zones whose value is the zone (EFFECT, the TIME ACTION).
// The fader keeps its own position while the value stays in that zone; a value set elsewhere puts it
// in the centre of the value's zone.
import { MIDI_MAX } from '../core/midi.ts';
import { zoneCenter, zoneIndexAt } from '../core/scale.ts';

export const zoneOf = (position: number, count: number, max = MIDI_MAX): number =>
  zoneIndexAt(position, count, max);

export function zoneFaderPosition(
  stored: number | undefined,
  index: number,
  count: number,
  max = MIDI_MAX,
): number {
  return stored !== undefined && zoneIndexAt(stored, count, max) === index
    ? stored
    : zoneCenter(index, count, max);
}
