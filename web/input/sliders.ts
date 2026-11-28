// A fader moved (pointer or key): a CTRL fader of the card, or a TIME editor fader.
import type { SceneId } from "../core/types.ts";
import { cardFader } from "../features/faders.ts";
import { screenFaderInput } from "../features/screens/controller.ts";
import { stepSlider } from "../ui/slider.ts";
import { cardState, store } from "../state/store.ts";

export function setSlider(input: HTMLInputElement, position: number): void {
  const id = input.dataset.scene as SceneId;
  const field = input.dataset.field!;
  if (input.closest(".screen-time")) {
    screenFaderInput(id, field, position);
    return;
  }
  if (!store.states) return;
  cardFader(field)?.input(position, { id, state: store.states[id], card: cardState(id) });
}

export function adjustSlider(input: HTMLInputElement, step: number): void {
  const next = stepSlider(input, step);
  if (next !== null) setSlider(input, next);
}
