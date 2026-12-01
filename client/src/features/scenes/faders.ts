// The CTRL faders of a scene card, in update order: what each shows and what moving it does.
import { effectName, effectOptions } from '../../core/effects.ts';
import { lampList, litLamps } from '../../core/lamps.ts';
import { fromMidi, MIDI_MAX, toMidi } from '../../core/midi.ts';
import { zoneCenter } from '../../core/scale.ts';
import type { NumericField, SceneId, SceneState } from '../../core/types.ts';
import type { FaderSpec } from '../../ui/slider.ts';
import { zoneFaderPosition, zoneOf } from '../../ui/zone-fader.ts';
import { cardState, type CardState, changeScene, store, touchScene } from '../../state/store.ts';
import { paintMask } from './mask.ts';

type CardFaderContext = { id: SceneId; state: SceneState; card: CardState };

// HUE, SATURATION, BRIGHTNESS and VELOCITY: MIDI positions of native values.
// Parameters never switch a scene on: an off scene stores them and applies them when powered.
const numeric = (field: NumericField): FaderSpec<CardFaderContext> => ({
  field,
  view: ({ state }) => {
    const position = toMidi(field, state[field]);
    return { position, text: String(Math.round(position)) };
  },
  input: (position, { id }) => changeScene(id, { [field]: fromMidi(field, position) }),
});

// EFFECT: one zone per effect; a command only when the fader enters another effect's zone.
const effect: FaderSpec<CardFaderContext> = {
  field: 'effect',
  view: ({ state, card }) => {
    const position = zoneFaderPosition(
      card.positions.effect,
      effectOptions.indexOf(state.effect),
      effectOptions.length,
    );
    return { position, text: effectName(state.effect), valueText: effectName(state.effect) };
  },
  input: (position, { id, state, card }) => {
    card.positions.effect = position;
    const next = effectOptions[zoneOf(position, effectOptions.length)];
    if (next === state.effect) touchScene(id);
    else changeScene(id, { effect: next });
  },
};

// MASK: the fader is a cursor over the lamps; the readout lists the lit ones.
const mask: FaderSpec<CardFaderContext> = {
  field: 'mask',
  view: ({ state, card }) => {
    const count = state.devices.length;
    const position = card.positions.mask ?? zoneCenter(0, count, MIDI_MAX);
    const lamp = zoneOf(position, count);
    return {
      position,
      fill: false,
      text: lampList(litLamps(state)),
      valueText: `LAMP ${lamp + 1} ${state.active.includes(state.devices[lamp]) ? 'ON' : 'OFF'}`,
    };
  },
  draw: (input, { state }) => paintMask(input.parentElement!, state),
  input: (position, { id, card }) => {
    card.positions.mask = position;
    touchScene(id);
  },
};

export const cardFaders: FaderSpec<CardFaderContext>[] = [
  numeric('hue'),
  numeric('saturation'),
  numeric('brightness'),
  numeric('velocity'),
  effect,
  mask,
];

export function applyCardFader(id: SceneId, field: string, position: number): void {
  if (!store.states) return;
  const fader = cardFaders.find((spec) => spec.field === field);
  fader?.input(position, { id, state: store.states[id], card: cardState(id) });
}
