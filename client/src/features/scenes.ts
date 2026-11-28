// The scene grid: one card per scene, mounted with the first state and drawn again on every scene change.
import type { SceneId } from '../core/types.ts';
import { onScaleBars } from '../ui/scale-observer.ts';
import { fitTitle, observeWholeColumns } from '../ui/whole-pixel.ts';
import { on } from '../state/events.ts';
import { cardState, store } from '../state/store.ts';
import { repaintMaskBars } from './mask.ts';
import { cardView, cardViews, SceneCardView } from './scene-card.ts';
import { renderScreen } from './screens/controller.ts';

function redraw(id: SceneId): void {
  if (!store.states) return;
  cardView(id).update(store.states[id], cardState(id));
  renderScreen(id);
}

export function createScenes(root: HTMLElement): void {
  observeWholeColumns(root);
  onScaleBars(repaintMaskBars);
  void document.fonts.ready.then(() =>
    root.querySelectorAll<HTMLElement>('h2 .pixel-label').forEach(fitTitle),
  );
  on('state', ({ first }) => {
    if (first) {
      for (const id of store.ids) {
        const view = new SceneCardView(id, store.states![id].devices.length);
        cardViews.set(id, view);
        view.mount(root);
      }
    }
    store.ids.forEach(redraw);
  });
  on('scene', redraw);
}
