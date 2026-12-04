// Pointer and form events of the scene grid: faders, tabs, screen buttons, power and scene selection.
import type { Keymap } from '../features/keymap.ts';
import { heldField, screenAction, setScreen, toggleLampMode } from '../features/scenes/index.ts';
import {
  cardState,
  changeScene,
  heldFields,
  releaseFaders,
  type ScreenName,
  store,
} from '../state/store.ts';
import { setSlider } from './sliders.ts';

export function bindPointer(root: HTMLElement, keymap: Keymap): void {
  // A held scene fader keeps its value against remote updates, then for the usual grace after release.
  root.addEventListener('pointerdown', (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement) || input.type !== 'range') return;
    const { scene, field, part } = input.dataset;
    if (store.mutationTarget && scene && field && !input.closest('.screen-time'))
      heldFields.add(`${scene}:${heldField(scene, field, Number(part ?? 1))}`);
  });
  window.addEventListener('pointerup', releaseFaders);
  window.addEventListener('pointercancel', releaseFaders);
  // A finger lifted while the page was hidden sends no pointerup; a field held forever would
  // ignore every remote update.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') releaseFaders();
  });

  root.addEventListener('input', (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement)) return;
    if (input.classList.contains('name-input')) {
      const sceneId = input.closest<HTMLElement>('.scene-card')!.dataset.scene;
      // The NEW draft card has no scene and keeps its own fields.
      if (!sceneId) return;
      const card = cardState(sceneId);
      if (input.classList.contains('num-input')) input.value = input.value.replace(/\D/g, '');
      else if (input.dataset.action === 'rename') card.confName = input.value;
      else {
        card.saveName = input.value;
        card.saveNameRevision++;
      }
      return;
    }
    if (input.type !== 'range') return;
    setSlider(input, input.valueAsNumber);
  });

  // A CONF field commits on Enter or when it loses focus.
  root.addEventListener('change', (event) => {
    const input = event.target;
    if (input instanceof HTMLInputElement && input.matches('.screen [data-action]'))
      void screenAction(input);
  });

  root.addEventListener('click', (event) => {
    const target = event.target as HTMLElement;
    const tab = target.closest<HTMLButtonElement>('button.scene-tab');
    if (tab) {
      setScreen(
        tab.closest<HTMLElement>('.scene-card')!.dataset.scene!,
        tab.dataset.screen as ScreenName,
      );
      return;
    }
    const lampMode = target.closest<HTMLButtonElement>('button.lamp-mode');
    if (lampMode) {
      toggleLampMode(lampMode.dataset.scene!);
      return;
    }
    const action = target.closest<HTMLElement>('.screen [data-action]');
    if (action) {
      void screenAction(action);
      return;
    }
    const button = target.closest<HTMLButtonElement>('button.power');
    if (button && store.states) {
      const id = button.dataset.scene!;
      changeScene(id, { power: !store.states[id].power });
    }
  });

  // Focus anywhere in a card selects it; the selection stays while focus is outside the cards.
  root.addEventListener('focusin', (event) => {
    const card = (event.target as HTMLElement).closest<HTMLElement>('.scene-card[data-scene]');
    if (!card) return;
    // A long CONF list scrolls inside its cell.
    if ((event.target as HTMLElement).closest('.screen:not(.controls)'))
      (event.target as HTMLElement).scrollIntoView({ block: 'nearest' });
    root.querySelector<HTMLElement>('.scene-card.is-selected')?.classList.remove('is-selected');
    store.selectedSceneId = card.dataset.scene!;
    card.classList.add('is-selected');
  });

  document.addEventListener('click', (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (!target.closest('.keymap')) keymap.menu.open = false;
  });
}
