// The scene parameters and their shortcuts: labels, KEYS rows and log keys all come from here.
import type { ParameterField } from '../core/types.ts';
import { requireUniqueShortcuts, shortcutCode, type ShortcutSpec } from '../ui/shortcut.ts';

export const parameterShortcuts: Record<ParameterField, ShortcutSpec> = {
  effect: { label: 'EFFECT', underlineIndex: 0 },
  velocity: { label: 'VELOCITY', underlineIndex: 0 },
  hue: { label: 'HUE', underlineIndex: 0 },
  saturation: { label: 'SATURATION', underlineIndex: 0 },
  brightness: { label: 'BRIGHTNESS', underlineIndex: 0 },
};
// NEW: opens the draft card of a new scene.
export const newSceneShortcut: ShortcutSpec = { label: 'NEW', underlineIndex: 0 };
export const keymapShortcut: ShortcutSpec = { label: 'KEYS', underlineIndex: 0 };
// MASK: a fader over the lamps of a Zigbee scene; Enter toggles the lamp whose zone the fader is in.
export const maskShortcut: ShortcutSpec = { label: 'MASK', underlineIndex: 0 };
// LAMP mode: HUE, SATURATION and BRIGHTNESS edit the lamp under the MASK cursor.
export const lampShortcut: ShortcutSpec = { label: 'LAMP', underlineIndex: 0 };
export const parameterOrder: ParameterField[] = [
  'hue',
  'saturation',
  'brightness',
  'effect',
  'velocity',
];
export const logKeys: Record<ParameterField, string> = {
  effect: 'eff',
  velocity: 'vel',
  hue: 'hue',
  saturation: 'sat',
  brightness: 'bri',
};

requireUniqueShortcuts(
  [
    ...parameterOrder.map((field) => parameterShortcuts[field]),
    maskShortcut,
    lampShortcut,
    keymapShortcut,
    newSceneShortcut,
  ],
  'Parameter',
);
export const parameterByCode = new Map(
  parameterOrder.map((field) => [shortcutCode(parameterShortcuts[field]), field]),
);
