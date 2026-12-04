import { partValues } from './parts.ts';
import type { LampField, SceneLamps, SceneState } from './types.ts';

// Numbers of the lit lamps, 1-based, in device order.
export const litLamps = (state: Pick<SceneState, 'devices' | 'active' | 'disabled'>): number[] =>
  state.devices.flatMap((device, i) =>
    state.active.includes(device) && !state.disabled.includes(device) ? [i + 1] : [],
  );
export const lampList = (numbers: number[]): string =>
  numbers.length ? numbers.join('·') : 'NONE';

// A lamp's hue, saturation and brightness: its own where set, else its part's (server `effective`).
// `part` is the lamp's part number (from 1).
export const lampValues = (
  state: Pick<SceneState, 'parts' | 'lamps'>,
  device: string,
  part = 1,
): Record<LampField, number> => {
  const own = state.lamps[device] ?? {};
  const base = partValues(state, part);
  return {
    hue: own.hue ?? base.hue,
    saturation: own.saturation ?? base.saturation,
    brightness: own.brightness ?? base.brightness,
  };
};

export const hasOwnValues = (lamps: SceneLamps, device: string): boolean =>
  Object.keys(lamps[device] ?? {}).length > 0;

// The whole lamp map with one field of one lamp set: PATCH replaces the map.
export const withLampField = (
  lamps: SceneLamps,
  device: string,
  field: LampField,
  value: number,
): SceneLamps => ({ ...lamps, [device]: { ...lamps[device], [field]: value } });

// The whole lamp map without a lamp's own values: it follows the scene again.
export const withoutLamp = (lamps: SceneLamps, device: string): SceneLamps =>
  Object.fromEntries(Object.entries(lamps).filter(([name]) => name !== device));
