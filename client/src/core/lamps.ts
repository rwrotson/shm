import type { SceneState } from './types.ts';

// Numbers of the lit lamps, 1-based, in device order.
export const litLamps = (state: Pick<SceneState, 'devices' | 'active' | 'disabled'>): number[] =>
  state.devices.flatMap((device, i) =>
    state.active.includes(device) && !state.disabled.includes(device) ? [i + 1] : [],
  );
export const lampList = (numbers: number[]): string =>
  numbers.length ? numbers.join('·') : 'NONE';
