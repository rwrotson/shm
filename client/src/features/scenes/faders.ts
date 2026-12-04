// The CTRL faders of a scene card, in update order: what each shows and what moving it does.
import { effectName, effectOptions } from '../../core/effects.ts';
import { hasOwnValues, lampList, lampValues, litLamps, withLampField } from '../../core/lamps.ts';
import { fromMidi, toMidi } from '../../core/midi.ts';
import { partKey, partValues } from '../../core/parts.ts';
import type {
  Field,
  LampField,
  NumericField,
  ParameterField,
  SceneId,
  SceneState,
} from '../../core/types.ts';
import type { FaderSpec } from '../../ui/slider.ts';
import { zoneFaderPosition, zoneOf } from '../../ui/zone-fader.ts';
import { cardState, type CardState, changeScene, store, touchScene } from '../../state/store.ts';
import { cursorLamp, editedLamp, maskPosition, paintMask } from './mask.ts';

type CardFaderContext = { id: SceneId; state: SceneState; card: CardState };

const isLampField = (field: NumericField): field is LampField => field !== 'velocity';

// The faders edit part 1 until the CTRL columns of the subscenes exist.
const PART = 1;

// The edit key a pressed fader edits, held against remote updates: MASK edits `active`, in LAMP
// mode HUE, SATURATION and BRIGHTNESS edit the whole `lamps` map, otherwise `parts.<n>.<field>`.
export function heldField(id: SceneId, field: string): Field {
  if (field === 'mask') return 'active';
  const state = store.states?.[id];
  const lamp = field === 'hue' || field === 'saturation' || field === 'brightness';
  if (lamp && state && editedLamp(state, cardState(id))) return 'lamps';
  return partKey(PART, field as ParameterField);
}

// HUE, SATURATION, BRIGHTNESS and VELOCITY: MIDI positions of native values; in LAMP mode the
// first three show and set the values of the lamp under the MASK cursor.
// Parameters never switch a scene on: an off scene stores them and applies them when powered.
const numeric = (field: NumericField): FaderSpec<CardFaderContext> => ({
  field,
  view: ({ state, card }) => {
    const lamp = isLampField(field) ? editedLamp(state, card) : null;
    const position = toMidi(
      field,
      lamp ? lampValues(state, lamp)[field as LampField] : partValues(state, PART)[field],
    );
    return { position, text: String(Math.round(position)) };
  },
  input: (position, { id, state, card }) => {
    const lamp = isLampField(field) ? editedLamp(state, card) : null;
    const value = fromMidi(field, position);
    if (lamp && isLampField(field))
      changeScene(id, { lamps: withLampField(state.lamps, lamp, field, value) });
    else changeScene(id, { [partKey(PART, field)]: value });
  },
});

// EFFECT: one zone per effect; a command only when the fader enters another effect's zone.
const effect: FaderSpec<CardFaderContext> = {
  field: 'effect',
  view: ({ state, card }) => {
    const { effect } = partValues(state, PART);
    const position = zoneFaderPosition(
      card.positions.effect,
      effectOptions.indexOf(effect),
      effectOptions.length,
    );
    return { position, text: effectName(effect), valueText: effectName(effect) };
  },
  input: (position, { id, state, card }) => {
    card.positions.effect = position;
    const next = effectOptions[zoneOf(position, effectOptions.length)];
    if (next === partValues(state, PART).effect) touchScene(id);
    else changeScene(id, { [partKey(PART, 'effect')]: next });
  },
};

// MASK: the fader is a cursor over the lamps; the readout lists the lit ones.
const mask: FaderSpec<CardFaderContext> = {
  field: 'mask',
  view: ({ state, card }) => {
    const position = maskPosition(state, card);
    const device = cursorLamp(state, card);
    const lamp = zoneOf(position, state.devices.length);
    const own = hasOwnValues(state.lamps, device) ? ' OWN' : '';
    return {
      position,
      fill: false,
      text: lampList(litLamps(state)),
      valueText: `LAMP ${lamp + 1} ${state.active.includes(device) ? 'ON' : 'OFF'}${own}`,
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
