// A fader moved (pointer or key): a CTRL fader of the card, or a TIME editor fader.
import { applyCardFader, screenFaderInput } from '../features/scenes/index.ts';
import { stepSlider } from '../ui/slider.ts';

export function setSlider(input: HTMLInputElement, position: number): void {
  const id = input.dataset.scene!;
  const field = input.dataset.field!;
  if (input.closest('.screen-time')) {
    screenFaderInput(id, field, position);
    return;
  }
  applyCardFader(id, field, position, Number(input.dataset.part ?? 1));
}

export function adjustSlider(input: HTMLInputElement, step: number): void {
  const next = stepSlider(input, step);
  if (next !== null) setSlider(input, next);
}
