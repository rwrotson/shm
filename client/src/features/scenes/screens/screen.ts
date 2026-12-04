// A tab screen of a scene card: it draws itself into its element and handles its buttons (by data-action).
import type { Library, SceneConfig, SceneId, SceneState } from '../../../core/types.ts';
import type { CardState } from '../../../state/store.ts';
import { stopResizeWithin } from '../../../ui/resize.ts';

export type ScreenContext = {
  id: SceneId;
  scene: SceneConfig;
  state: SceneState;
  card: CardState;
  library: Library;
  // The screen's element in the card.
  element: HTMLElement;
  // Draws the open screen again.
  redraw(): void;
};

export type ScreenModule = {
  render(context: ScreenContext): void;
  actions: Record<string, (button: HTMLElement, context: ScreenContext) => void | Promise<void>>;
  // Esc inside the screen: true when the screen handled it; otherwise the card returns to CTRL.
  escape?(context: ScreenContext): boolean;
};

// Replaces the screen's markup when it changed, keeping focus on the same control.
export function showMarkup(
  context: ScreenContext,
  markup: string,
  after?: (element: HTMLElement) => void,
): void {
  const { element, card } = context;
  if (card.markup === markup) return;
  const focused = element.contains(document.activeElement)
    ? (document.activeElement as HTMLElement).dataset.key
    : undefined;
  stopResizeWithin(element);
  element.innerHTML = markup;
  card.markup = markup;
  after?.(element);
  if (focused)
    element
      .querySelector<HTMLElement>(`[data-key="${CSS.escape(focused)}"]`)
      ?.focus({ preventScroll: true });
}
