// The tab screens of each card: which one is open, drawing it and routing its buttons and Esc.
import type { SceneId } from '../../../core/types.ts';
import { setActiveTab } from '../../../ui/tabs.ts';
import { cardState, scenes, type ScreenName, store } from '../../../state/store.ts';
import { cardView } from '../scene-card.ts';
import { conf } from './conf.ts';
import type { ScreenContext, ScreenModule } from './screen.ts';
import { disarm, load, save } from './slots.ts';
import { editorInput, time } from './time.ts';

const modules: Record<Exclude<ScreenName, 'ctrl'>, ScreenModule> = { save, load, conf, time };

function screenContext(id: SceneId): (ScreenContext & { module: ScreenModule }) | null {
  if (!store.states?.[id]) return null;
  const card = cardState(id);
  if (card.screen === 'ctrl') return null;
  return {
    id,
    scene: scenes.get(id)!,
    state: store.states[id],
    card,
    library: store.library,
    element: cardView(id).screens.get(card.screen)!,
    redraw: () => renderScreen(id),
    module: modules[card.screen],
  };
}

// Draws the open tab screen (CTRL is the card's faders, drawn by the card).
export function renderScreen(id: SceneId): void {
  const context = screenContext(id);
  context?.module.render(context);
}

export function setScreen(id: SceneId, name: ScreenName, focusTab = false): void {
  const card = cardState(id);
  card.screen = name;
  card.draft = null;
  card.picker = null;
  if (name !== 'ctrl') card.lampMode = false;
  disarm(card);
  const view = cardView(id);
  view.screens.forEach((screen, key) => {
    const active = key === name;
    screen.classList.toggle('is-active', active);
    screen.toggleAttribute('inert', !active);
  });
  setActiveTab(view.tabs, name);
  card.markup = null;
  renderScreen(id);
  if (focusTab)
    view.tabs
      .querySelector<HTMLElement>(`.scene-tab[data-screen="${name}"]`)!
      .focus({ preventScroll: true });
}

// A screen button (data-action) was pressed.
export async function screenAction(button: HTMLElement): Promise<void> {
  const id = button.closest<HTMLElement>('.scene-card')!.dataset.scene!;
  const context = screenContext(id);
  await context?.module.actions[button.dataset.action!]?.(button, context);
}

// Esc in a screen: the screen's own step back (the TIME editor), else back to CTRL.
export function screenEscape(id: SceneId): void {
  const context = screenContext(id);
  if (!context?.module.escape?.(context)) setScreen(id, 'ctrl', true);
}

// A TIME editor fader moved.
export function screenFaderInput(id: SceneId, field: string, position: number): void {
  const context = screenContext(id);
  if (context?.module === time) editorInput(context, field, position);
}
