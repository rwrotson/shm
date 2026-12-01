// Scene screens behind the card tabs: CTRL (the faders), SAVE, LOAD, CONF and TIME.
import type { Action } from '../../../core/types.ts';
import type { ScreenName } from '../../../state/store.ts';

export const SCREENS: readonly { name: ScreenName; label: string }[] = [
  { name: 'ctrl', label: 'CTRL' },
  { name: 'save', label: 'SAVE' },
  { name: 'load', label: 'LOAD' },
  { name: 'conf', label: 'CONF' },
  { name: 'time', label: 'TIME' },
];
export const DAYS = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];
export const MAX_SCHEDULE = 6;

export const pad = (value: number): string => String(value).padStart(2, '0');
export const slotLabel = (slot: number): string => pad(slot);
export const actionLabel = (action: Action): string =>
  'preset' in action ? `>${pad(action.preset)}` : 'OFF';
// ACTION fader zones: OFF, then one per preset slot.
export const actionOptions = (slots: number): Action[] => [
  { power: false },
  ...Array.from({ length: slots }, (_, i) => ({ preset: i + 1 })),
];
