// Every key of the panel in one table: two scopes, each tried in order until a binding matches. The
// card scope gets keys inside a scene card first; the global scope then gets every key on the page.
// Bindings with `help` are the rows of the KEYS menu, in `help.rank` order, so the menu always lists
// the keys that work.
import type { SceneId } from '../core/types.ts';
import { shortcutCharacter, shortcutCode } from '../ui/shortcut.ts';
import {
  cardState,
  changeScene,
  firstOfKind,
  isDynamic,
  sceneNumbers,
  store,
} from '../state/store.ts';
import type { Keymap } from './keymap.ts';
import {
  keymapShortcut,
  newSceneShortcut,
  lampShortcut,
  maskShortcut,
  parameterByCode,
  parameterOrder,
  parameterShortcuts,
} from './parameters.ts';
import {
  draftKey,
  openDraft,
  sceneCardElement,
  sceneFader,
  scenePowerButton,
  screenAction,
  leaveLampMode,
  resetLamp,
  screenEscape,
  toggleLamp,
  toggleLampMode,
} from './scenes/index.ts';

export type KeyContext = {
  event: KeyboardEvent;
  target: HTMLElement;
  keymap: Keymap;
  adjust: (input: HTMLInputElement, step: number) => void;
};
export type Binding = {
  // A matching binding gets the key; later bindings of its scope do not.
  match(context: KeyContext): boolean;
  run(context: KeyContext): void;
  help?: { rank: number; key: () => string; label: string };
};

const NAVIGABLE =
  'button.power, input[type=range], .screen button, .name-input, .scene-tab, .scene-draft button';
const isRange = (target: HTMLElement): target is HTMLInputElement =>
  target instanceof HTMLInputElement && target.type === 'range';
const noCommand = ({ altKey, ctrlKey, metaKey }: KeyboardEvent): boolean =>
  !altKey && !ctrlKey && !metaKey;
const plain = (event: KeyboardEvent): boolean => noCommand(event) && !event.shiftKey;
const isKey = (event: KeyboardEvent, ...keys: string[]): boolean => keys.includes(event.key);
const sceneOf = (target: HTMLElement): SceneId | undefined =>
  target.closest<HTMLElement>('.scene-card')?.dataset.scene;

// Keyboard order in a card: power, the active screen's controls, the tabs.
function focusables(element: HTMLElement): HTMLElement[] {
  return [
    ...element.querySelectorAll<HTMLElement>(
      'button.power, .screen.is-active input:not(:disabled), .screen.is-active button:not(:disabled), .scene-tab, .scene-draft input:not(:disabled), .scene-draft button:not(:disabled)',
    ),
  ];
}

// The same control in the next scene, or else the control in the same CTRL row (MASK ↔ EFFECT), or the same position.
function moveAcross({ event, target }: KeyContext): void {
  event.preventDefault();
  const { ids } = store;
  const nextId = ids[ids.indexOf(sceneOf(target)!) + (event.key === 'ArrowRight' ? 1 : -1)];
  if (!nextId) return;
  const current = target.closest<HTMLElement>('.scene-card')!;
  const nextCard = sceneCardElement(nextId);
  const rows = (element: HTMLElement) => [
    ...element.querySelectorAll<HTMLElement>('.controls > .slider-row'),
  ];
  const row = rows(current).indexOf(target.closest<HTMLElement>('.slider-row')!);
  const others = focusables(nextCard);
  const next =
    others.find((control) => control.dataset.key === target.dataset.key) ??
    (row >= 0 && nextCard.querySelector('.controls.is-active')
      ? rows(nextCard)[row]?.querySelector<HTMLElement>('input[type=range]')
      : undefined) ??
    others[Math.min(focusables(current).indexOf(target), others.length - 1)];
  next?.focus({ preventScroll: true });
}

const ADJUST_KEYS = ['+', '=', '-'];
const isAdjust = (event: KeyboardEvent): boolean =>
  ADJUST_KEYS.includes(event.key) || event.code === 'NumpadAdd' || event.code === 'NumpadSubtract';

export const cardKeys: Binding[] = [
  // The NEW draft: Esc cancels, Enter in NAME creates.
  {
    match: ({ event, target }) =>
      noCommand(event) &&
      !event.shiftKey &&
      !!target.closest('.scene-draft') &&
      (event.key === 'Escape' || (event.key === 'Enter' && target.matches('.name-input'))),
    run: ({ event, target }) => void draftKey(event, target),
  },
  {
    match: ({ event, target }) => isRange(target) && noCommand(event) && isAdjust(event),
    run: ({ event, target, adjust }) => {
      event.preventDefault();
      adjust(
        target as HTMLInputElement,
        event.key === '+' || event.key === '=' || event.code === 'NumpadAdd' ? 1 : -1,
      );
    },
    help: { rank: 13, key: () => '= + −', label: 'ADJUST' },
  },
  {
    match: ({ event, target }) =>
      target instanceof HTMLInputElement &&
      target.dataset.field === 'mask' &&
      event.key === 'Enter' &&
      plain(event),
    run: ({ event, target }) => {
      event.preventDefault();
      toggleLamp(target.dataset.scene!, (target as HTMLInputElement).valueAsNumber);
    },
    help: { rank: 9, key: () => 'ENTER', label: 'LAMP IN MASK' },
  },
  // In LAMP mode Esc on CTRL leaves it and Delete or Backspace resets the lamp under the cursor.
  {
    match: ({ event, target }) =>
      !!sceneOf(target) &&
      !!target.closest('.screen.controls') &&
      event.key === 'Escape' &&
      cardState(sceneOf(target)!).lampMode,
    run: ({ event, target }) => {
      event.preventDefault();
      leaveLampMode(sceneOf(target)!);
    },
  },
  {
    match: ({ event, target }) =>
      !!sceneOf(target) &&
      plain(event) &&
      isKey(event, 'Delete', 'Backspace') &&
      !target.closest('.screen:not(.controls)') &&
      cardState(sceneOf(target)!).lampMode,
    run: ({ event, target }) => {
      event.preventDefault();
      resetLamp(sceneOf(target)!);
    },
    help: { rank: 9.6, key: () => 'DEL', label: 'LAMP RESET' },
  },
  // Esc leaves the TIME editor, then any screen for CTRL.
  {
    match: ({ event, target }) =>
      !!sceneOf(target) && event.key === 'Escape' && !!target.closest('.screen:not(.controls)'),
    run: ({ event, target }) => {
      event.preventDefault();
      screenEscape(sceneOf(target)!);
    },
  },
  // Delete or Backspace on a filled SAVE slot asks to delete it.
  {
    match: ({ event, target }) =>
      !!sceneOf(target) &&
      plain(event) &&
      isKey(event, 'Delete', 'Backspace') &&
      target.matches('[data-action="save"]'),
    run: ({ event, target }) => {
      const remove = target.parentElement!.querySelector<HTMLElement>('[data-action="delete"]');
      if (!remove) return;
      event.preventDefault();
      void screenAction(remove);
    },
  },
  // Delete or Backspace on a CONF lamp or strip asks to delete it.
  {
    match: ({ event, target }) =>
      !!sceneOf(target) &&
      plain(event) &&
      isKey(event, 'Delete', 'Backspace') &&
      target.matches('.screen-conf [data-action="device"]'),
    run: ({ event, target }) => {
      event.preventDefault();
      void screenAction(
        target.parentElement!.querySelector<HTMLElement>('[data-action="remove"]')!,
      );
    },
  },
  // Shift+↑/↓ on a CONF lamp moves it in the scene (the MASK order).
  {
    match: ({ event, target }) =>
      !!target.closest('.screen-conf .row-line')?.querySelector('[data-action="up"]') &&
      noCommand(event) &&
      event.shiftKey &&
      isKey(event, 'ArrowDown', 'ArrowUp'),
    run: ({ event, target }) => {
      event.preventDefault();
      const move = target
        .closest('.row-line')!
        .querySelector<HTMLButtonElement>(
          `[data-action="${event.key === 'ArrowUp' ? 'up' : 'down'}"]`,
        )!;
      if (!move.disabled) void screenAction(move);
    },
    help: { rank: 12.5, key: () => 'SHIFT + ↑ ↓', label: 'MOVE LAMP' },
  },
  {
    match: ({ event, target }) =>
      target.matches(NAVIGABLE) && plain(event) && isKey(event, 'ArrowDown', 'ArrowUp'),
    run: ({ event, target }) => {
      const controls = focusables(target.closest<HTMLElement>('.scene-card')!);
      const next = controls[controls.indexOf(target) + (event.key === 'ArrowDown' ? 1 : -1)];
      event.preventDefault();
      next?.focus({ preventScroll: true });
    },
    help: { rank: 10, key: () => '↑ ↓', label: 'PARAMETER' },
  },
  {
    match: ({ event, target }) =>
      target.matches(NAVIGABLE) &&
      !target.matches('.name-input') &&
      isKey(event, 'ArrowLeft', 'ArrowRight') &&
      noCommand(event) &&
      event.shiftKey,
    run: ({ event, target, adjust }) => {
      if (!isRange(target)) return;
      event.preventDefault();
      adjust(target, event.key === 'ArrowRight' ? 1 : -1);
    },
    help: { rank: 12, key: () => 'SHIFT + ← →', label: 'ADJUST' },
  },
  {
    match: ({ event, target }) =>
      target.matches(NAVIGABLE) &&
      !target.matches('.name-input') &&
      isKey(event, 'ArrowLeft', 'ArrowRight') &&
      plain(event),
    run: moveAcross,
    help: { rank: 11, key: () => '← →', label: 'SCENE / SAME PARAMETER' },
  },
];

// Moves focus to a control and closes the KEYS menu.
function focusControl(
  control: HTMLElement | null | undefined,
  { event, keymap }: KeyContext,
): void {
  if (!control) return;
  event.preventDefault();
  keymap.menu.open = false;
  control.focus({ preventScroll: true });
}

const fader = (id: SceneId | null | undefined, field: string) =>
  id ? sceneFader(id, field) : undefined;
const sceneByCode = (code: string): SceneId | undefined =>
  store.ids.find((id) => shortcutCode(sceneNumbers.get(id)!) === code);
const isTextInput = (target: HTMLElement): boolean =>
  (target instanceof HTMLInputElement && target.type !== 'range') ||
  target instanceof HTMLSelectElement ||
  target instanceof HTMLTextAreaElement ||
  target.isContentEditable;

export const globalKeys: Binding[] = [
  // Shortcuts never take keys with command modifiers or while composing text.
  { match: ({ event }) => !noCommand(event) || event.isComposing, run: () => undefined },
  {
    match: ({ event, keymap }) => event.key === 'Escape' && keymap.menu.open,
    run: ({ event, keymap }) => {
      event.preventDefault();
      keymap.menu.open = false;
      keymap.toggle.focus({ preventScroll: true });
    },
    help: { rank: 14, key: () => 'ESC', label: 'CLOSE' },
  },
  // Text fields keep their keys.
  { match: ({ target }) => isTextInput(target), run: () => undefined },
  {
    match: ({ event }) => event.code === shortcutCode(keymapShortcut) || event.key === '?',
    run: ({ event, keymap }) => {
      event.preventDefault();
      keymap.menu.open = !keymap.menu.open;
      keymap.toggle.focus({ preventScroll: true });
    },
    help: {
      rank: 0,
      key: () => `${shortcutCharacter(keymapShortcut)} / ?`,
      label: keymapShortcut.label,
    },
  },
  // NEW opens the draft card of a new scene.
  {
    match: ({ event }) => event.code === shortcutCode(newSceneShortcut),
    run: ({ event, keymap }) => {
      event.preventDefault();
      keymap.menu.open = false;
      openDraft();
    },
    help: { rank: 0.5, key: () => shortcutCharacter(newSceneShortcut), label: 'NEW SCENE' },
  },
  // Scene numbers 1–9 focus the scene's power box.
  {
    match: ({ event }) => sceneByCode(event.code) !== undefined,
    run: (context) => focusControl(scenePowerButton(sceneByCode(context.event.code)!), context),
    help: {
      rank: 1,
      label: 'SCENE',
      key: () => {
        const first = shortcutCharacter(sceneNumbers.get(store.ids[0])!);
        const last = shortcutCharacter(sceneNumbers.get(store.ids.at(-1)!)!);
        return first === last ? first : `${first}–${last}`;
      },
    },
  },
  {
    match: ({ event }) => event.code === 'Space',
    run: ({ event, target }) => {
      const id = store.selectedSceneId;
      if (event.repeat || !id || target.closest('button, summary')) return;
      event.preventDefault();
      if (store.states) changeScene(id, { power: !store.states[id].power });
    },
    help: { rank: 2, key: () => 'SPACE', label: 'POWER' },
  },
  // MASK: the selected Zigbee scene's, else the first one's.
  {
    match: ({ event }) => event.code === shortcutCode(maskShortcut),
    run: (context) => {
      const selected = store.selectedSceneId;
      focusControl(
        fader(selected && !isDynamic(selected) ? selected : firstOfKind('zigbee'), 'mask'),
        context,
      );
    },
    help: { rank: 8, key: () => shortcutCharacter(maskShortcut), label: maskShortcut.label },
  },
  // LAMP mode on the selected Zigbee scene, else the first one; MASK takes focus to pick the lamp.
  {
    match: ({ event }) => event.code === shortcutCode(lampShortcut),
    run: (context) => {
      const selected = store.selectedSceneId;
      const id = selected && !isDynamic(selected) ? selected : firstOfKind('zigbee');
      if (!id) return;
      toggleLampMode(id);
      focusControl(fader(id, 'mask'), context);
    },
    help: { rank: 8.5, key: () => shortcutCharacter(lampShortcut), label: 'LAMP MODE' },
  },
  // Parameters: in the selected scene; EFFECT and VELOCITY exist only in strip scenes.
  ...parameterOrder.map((field, i): Binding => ({
    match: ({ event }) => parameterByCode.get(event.code) === field,
    run: (context) => {
      const selected = store.selectedSceneId;
      const id =
        field === 'effect' || field === 'velocity'
          ? selected && isDynamic(selected)
            ? selected
            : firstOfKind('strip')
          : (selected ?? store.ids[0]);
      focusControl(fader(id, field), context);
    },
    help: {
      rank: 3 + i,
      key: () => shortcutCharacter(parameterShortcuts[field]),
      label: parameterShortcuts[field].label,
    },
  })),
];

// The KEYS menu rows: key and label.
export function keyHelp(): { key: string; label: string }[] {
  return [...cardKeys, ...globalKeys]
    .flatMap((binding) => (binding.help ? [binding.help] : []))
    .sort((a, b) => a.rank - b.rank)
    .map((help) => ({ key: help.key(), label: help.label }));
}
