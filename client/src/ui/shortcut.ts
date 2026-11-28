// Shortcut descriptors: one spec gives both the key and its visible mark, so they never drift apart.
import { checkMarkGlyph, pixelText } from './pixel-label.ts';

export type ShortcutSpec = { label: string; underlineIndex: number };

export function shortcutCharacter(spec: ShortcutSpec): string {
  const character = spec.label[spec.underlineIndex];
  if (!character || !/^[A-Z0-9]$/.test(character))
    throw new Error(`Invalid shortcut in ${spec.label}`);
  checkMarkGlyph(character);
  return character;
}

export function shortcutCode(spec: ShortcutSpec): string {
  const character = shortcutCharacter(spec);
  return /^[0-9]$/.test(character) ? `Digit${character}` : `Key${character}`;
}

export function shortcutLabel(spec: ShortcutSpec): string {
  shortcutCharacter(spec);
  return pixelText(spec.label, spec.underlineIndex);
}

// Scene numbers 01–09: the second digit is the shortcut.
export function sceneNumberLabel(spec: ShortcutSpec): string {
  const digit = shortcutCharacter(spec);
  if (spec.label.length !== 2 || spec.underlineIndex !== 1 || !/^\d$/.test(digit)) {
    throw new Error(`Invalid scene number ${spec.label}`);
  }
  return shortcutLabel(spec);
}

export function requireUniqueShortcuts(specs: ShortcutSpec[], group: string): void {
  if (new Set(specs.map(shortcutCode)).size !== specs.length)
    throw new Error(`${group} shortcuts must be unique`);
}
