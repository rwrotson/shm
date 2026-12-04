// The CTRL faders of a scene card, in update order: what each shows and what moving it does.
import { effectCode, effectName, effectOptions } from '../../core/effects.ts';
import { hasOwnValues, lampList, lampValues, litLamps, withLampField } from '../../core/lamps.ts';
import { fromMidi, toMidi } from '../../core/midi.ts';
import { partKey, partOfDevice, partValues } from '../../core/parts.ts';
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
import {
  cardState,
  type CardState,
  changeScene,
  scenes,
  store,
  touchScene,
} from '../../state/store.ts';
import { cursorLamp, editedLamp, maskPosition, paintMask } from './mask.ts';

type CardFaderContext = { id: SceneId; state: SceneState; card: CardState };
// A CTRL fader and the part (CTRL column, from 1) it edits; MASK belongs to the whole scene (part 1).
export type CardFader = FaderSpec<CardFaderContext> & { part: number };

const isLampField = (field: NumericField): field is LampField => field !== 'velocity';

// The key of a fader in its card: the field, with the part number after the first column.
export const faderKey = (field: string, part: number): string =>
  part === 1 ? field : `${field}:${part}`;

// The part of a scene's lamp under LAMP mode, from the setup's subscenes.
const lampPart = (id: SceneId, lamp: string): number =>
  partOfDevice(scenes.get(id)?.subscenes ?? [], lamp);

// The lamp that HUE, SATURATION and BRIGHTNESS of `part` edit: the one under the MASK cursor in
// LAMP mode when it belongs to that part, else none (the part's own values).
const partLamp = (id: SceneId, state: SceneState, card: CardState, part: number): string | null => {
  const lamp = editedLamp(state, card);
  return lamp !== null && lampPart(id, lamp) === part ? lamp : null;
};

// The edit key a pressed fader edits, held against remote updates: MASK edits `active`, in LAMP
// mode HUE, SATURATION and BRIGHTNESS of the lamp's part edit the whole `lamps` map, otherwise
// `parts.<n>.<field>`.
export function heldField(id: SceneId, field: string, part = 1): Field {
  if (field === 'mask') return 'active';
  const state = store.states?.[id];
  const lamp = field === 'hue' || field === 'saturation' || field === 'brightness';
  if (lamp && state && partLamp(id, state, cardState(id), part)) return 'lamps';
  return partKey(part, field as ParameterField);
}

// HUE, SATURATION, BRIGHTNESS and VELOCITY of a part: MIDI positions of native values; in LAMP mode
// the first three of the lamp's part show and set the values of the lamp under the MASK cursor.
// Parameters never switch a scene on: an off scene stores them and applies them when powered.
const numeric = (field: NumericField, part: number): CardFader => ({
  field,
  part,
  view: ({ id, state, card }) => {
    const lamp = isLampField(field) ? partLamp(id, state, card, part) : null;
    const position = toMidi(
      field,
      lamp ? lampValues(state, lamp, part)[field as LampField] : partValues(state, part)[field],
    );
    return { position, text: String(Math.round(position)) };
  },
  input: (position, { id, state, card }) => {
    const lamp = isLampField(field) ? partLamp(id, state, card, part) : null;
    const value = fromMidi(field, position);
    if (lamp && isLampField(field))
      changeScene(id, { lamps: withLampField(state.lamps, lamp, field, value) });
    else changeScene(id, { [partKey(part, field)]: value });
  },
});

// EFFECT of a part: one zone per effect; a command only when the fader enters another effect's
// zone. With several parts the readout is the three-letter code (effectCode).
const effect = (part: number, parts: number): CardFader => ({
  field: 'effect',
  part,
  view: ({ state, card }) => {
    const { effect } = partValues(state, part);
    const position = zoneFaderPosition(
      card.positions.effect?.[part],
      effectOptions.indexOf(effect),
      effectOptions.length,
    );
    return {
      position,
      text: parts > 1 ? effectCode(effect) : effectName(effect),
      valueText: effectName(effect),
    };
  },
  input: (position, { id, state, card }) => {
    (card.positions.effect ??= {})[part] = position;
    const next = effectOptions[zoneOf(position, effectOptions.length)];
    if (next === partValues(state, part).effect) touchScene(id);
    else changeScene(id, { [partKey(part, 'effect')]: next });
  },
});

// MASK: the fader is a cursor over the lamps; the readout lists the lit ones.
const mask: CardFader = {
  field: 'mask',
  part: 1,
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
  draw: (input, { id, state }) => paintMask(input.parentElement!, id, state),
  input: (position, { id, card }) => {
    card.positions.mask = position;
    touchScene(id);
  },
};

const faderTables = new Map<number, CardFader[]>();

// The CTRL faders of a scene with `parts` parts, in update order: MASK, then every part's fields.
export function cardFaders(parts: number): CardFader[] {
  let table = faderTables.get(parts);
  if (!table) {
    table = [mask];
    for (let part = 1; part <= parts; part++)
      table.push(
        numeric('hue', part),
        numeric('saturation', part),
        numeric('brightness', part),
        numeric('velocity', part),
        effect(part, parts),
      );
    faderTables.set(parts, table);
  }
  return table;
}

export function applyCardFader(id: SceneId, field: string, position: number, part = 1): void {
  if (!store.states) return;
  const fader = cardFaders(scenes.get(id)?.subscenes.length ?? 1).find(
    (spec) => spec.field === field && spec.part === part,
  );
  fader?.input(position, { id, state: store.states[id], card: cardState(id) });
}
