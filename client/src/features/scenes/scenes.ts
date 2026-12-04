// The scene grid: one card per scene, mounted with the first state and drawn again on every scene change.
import type { SceneId } from '../../core/types.ts';
import { onScaleBars } from '../../ui/scale-observer.ts';
import { fitTitle, observeWholeColumns } from '../../ui/whole-pixel.ts';
import { on } from '../../state/events.ts';
import { mountDraft } from './draft.ts';
import { cardState, store } from '../../state/store.ts';
import { repaintMaskBars } from './mask.ts';
import { cardView, clearSceneCards, mountSceneCard } from './scene-card.ts';
import { renderScreen, setScreen } from './screens/controller.ts';

function redraw(id: SceneId): void {
  if (!store.states) return;
  cardView(id).update(store.states[id], cardState(id));
  renderScreen(id);
}

// The control with focus before the cards are rebuilt: its scene and data-key.
function focusedControl(root: HTMLElement): { id: SceneId; key: string | undefined } | null {
  const active = document.activeElement;
  const id =
    active instanceof HTMLElement && root.contains(active)
      ? active.closest<HTMLElement>('.scene-card')?.dataset.scene
      : undefined;
  return id ? { id, key: (active as HTMLElement).dataset.key } : null;
}

// After a setup edit the server rebuilds and the cards are drawn again: reopen the tab screens that
// were open and put the focus back on the same control, or on the tab when it is gone.
function reopenScreens(focus: ReturnType<typeof focusedControl>): void {
  for (const [id, name] of store.carriedScreens) {
    if (store.ids.includes(id)) setScreen(id, name);
  }
  store.carriedScreens.clear();
  if (!focus || !store.ids.includes(focus.id)) return;
  const card = cardView(focus.id);
  const control = focus.key
    ? card.element.querySelector<HTMLElement>(`[data-key="${CSS.escape(focus.key)}"]`)
    : null;
  (control ?? card.element.querySelector<HTMLElement>('.scene-tab[aria-pressed="true"]'))?.focus({
    preventScroll: true,
  });
}

// A scene just created opens on its CONF, with the focus on the tab, once its card exists.
function revealCreated(): void {
  const id = store.openScene;
  if (!id || !store.states || !store.ids.includes(id)) return;
  store.openScene = null;
  setScreen(id, 'conf', true);
  cardView(id).element.scrollIntoView({ block: 'nearest' });
}

export function createScenes(root: HTMLElement): void {
  observeWholeColumns(root);
  onScaleBars(repaintMaskBars);
  void document.fonts.ready.then(() =>
    root.querySelectorAll<HTMLElement>('h2 .pixel-label').forEach(fitTitle),
  );
  on('state', ({ first }) => {
    if (first) {
      const focus = focusedControl(root);
      clearSceneCards(root);
      for (const id of store.ids) {
        mountSceneCard(root, id, store.states![id].devices.length);
      }
      mountDraft(root);
      store.ids.forEach(redraw);
      reopenScreens(focus);
      revealCreated();
      return;
    }
    store.ids.forEach(redraw);
  });
  on('scene', redraw);
  on('created', revealCreated);
}
