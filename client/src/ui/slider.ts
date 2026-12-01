// Fader row: a label, a right-aligned readout and a bar scale under a transparent range input.
// Every fader of the panel (scene parameters, MASK, the TIME editor) is built and updated here.
import { markup } from './html.ts';
import { MIDI_MAX } from '../core/midi.ts';
import { zoneBoundaries } from '../core/scale.ts';

export type SliderProps = {
  // Becomes slider-<field>, data-value, data-field and data-key="field:<field>".
  field: string;
  // Label markup (a pixel label).
  label: string;
  scene: string;
  ariaLabel: string;
  max?: number;
  step?: 'any' | number;
  // Zone ticks over the scale (zoneTicks).
  ticks?: string;
};

export function sliderRow({
  field,
  label,
  scene,
  ariaLabel,
  max = MIDI_MAX,
  step = 'any',
  ticks = '',
}: SliderProps): string {
  return markup`<label class="slider-row slider-${field}"><span class="slider-label">${label}</span>
    <span class="slider-readout"><span class="slider-value" data-value="${field}"></span></span>
    <span class="scale-track" aria-hidden="true"></span>${ticks}
    <input type="range" min="0" max="${max}" step="${step}" data-scene="${scene}" data-field="${field}" data-key="field:${field}" aria-label="${ariaLabel}"></label>`;
}

// Ticks at the boundaries of `count` equal zones; the scale observer places them in the gaps between bars.
export function zoneTicks(count: number, max = MIDI_MAX): string {
  return markup`<span class="zone-ticks" data-scale-max="${max}" aria-hidden="true">${zoneBoundaries(
    count,
    max,
  )
    .map((boundary) => markup`<span class="zone-tick" data-boundary="${boundary}"></span>`)
    .join('')}</span>`;
}

// An empty row that keeps the rows of a scene aligned: the bar pattern as a 1px line.
export const sliderPlaceholder = (): string =>
  markup`<div class="slider-row control-placeholder" aria-hidden="true"></div>`;

type SliderView = {
  position: number;
  text: string;
  valueText?: string;
  // Fill the scale up to the position (MASK paints its own zones instead).
  fill?: boolean;
};

// Shows a position without moving a fader that is being dragged or keyed.
function setSliderView(
  input: HTMLInputElement,
  { position, text, valueText, fill = true }: SliderView,
): void {
  if (document.activeElement !== input) input.value = String(position);
  if (fill)
    input.parentElement!.style.setProperty('--fill', `${(position / Number(input.max)) * 100}%`);
  if (valueText !== undefined) input.setAttribute('aria-valuetext', valueText);
  input.parentElement!.querySelector<HTMLElement>('.slider-value')!.textContent = text;
}

// A fader of the panel: what it shows for a context and what moving it does. The card faders
// (features/scenes/faders.ts) and the TIME editor's are tables of these.
export type FaderSpec<C> = {
  field: string;
  view(context: C): SliderView;
  // Further drawing after the readout (MASK paints its lamp zones).
  draw?(input: HTMLInputElement, context: C): void;
  // The fader moved to `position`.
  input(position: number, context: C): void;
};

export function showFader<C>(spec: FaderSpec<C>, input: HTMLInputElement, context: C): void {
  setSliderView(input, spec.view(context));
  spec.draw?.(input, context);
}

// One step of a keyboard adjustment, clamped to the input's range.
export function stepSlider(input: HTMLInputElement, step: number): number | null {
  const current = input.valueAsNumber;
  const next = Math.max(Number(input.min), Math.min(Number(input.max), current + step));
  if (next === current) return null;
  input.value = String(next);
  return next;
}
