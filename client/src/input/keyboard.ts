// Keyboard dispatch: keys inside the scene grid go through the card bindings, then every key through the
// global ones (features/keys.ts); in each scope the first matching binding takes the key.
import { type Binding, cardKeys, globalKeys, type KeyContext } from '../features/keys.ts';
import type { Keymap } from '../features/keymap.ts';
import { adjustSlider } from './sliders.ts';

function dispatch(bindings: Binding[], event: KeyboardEvent, keymap: Keymap): void {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;
  const context: KeyContext = { event, target, keymap, adjust: adjustSlider };
  bindings.find((binding) => binding.match(context))?.run(context);
}

export function bindKeyboard(root: HTMLElement, keymap: Keymap): void {
  root.addEventListener('keydown', (event) => dispatch(cardKeys, event, keymap));
  document.addEventListener('keydown', (event) => dispatch(globalKeys, event, keymap));
}
