// KEYS: the header toggle (its K opens the menu) and the keyboard help, generated from the key table (keys.ts).
import { markup, text } from '../ui/html.ts';
import { pixelText } from '../ui/pixel-label.ts';
import { shortcutLabel } from '../ui/shortcut.ts';
import { on } from '../state/events.ts';
import { keyHelp } from './keys.ts';
import { keymapShortcut } from './parameters.ts';

const keymapRow = (key: string, description: string): string =>
  markup`<dt><kbd>${text(key)}</kbd></dt><dd>${text(description)}</dd>`;

// The menu: a <details> whose <summary> is the KEYS toggle.
export type Keymap = { menu: HTMLDetailsElement; toggle: HTMLElement };

export function createKeymap(menu: HTMLDetailsElement): Keymap {
  const toggle = menu.querySelector<HTMLElement>('summary')!;
  toggle.innerHTML = markup`<span class="key-icon" aria-hidden="true">${pixelText('K')}</span>${shortcutLabel(keymapShortcut)}`;
  const list = menu.querySelector<HTMLElement>('dl')!;
  on('setup', () => renderKeymap(list));
  return { menu, toggle };
}

function renderKeymap(list: HTMLElement): void {
  list.innerHTML = keyHelp()
    .map(({ key, label }) => keymapRow(key, label))
    .join('');
}
