// Scene card: the header (number box = power button, title), the colour square, the screens (CTRL
// faders and the tab screens) and the foot (tabs, status). A view keeps its elements, so an update
// touches them directly.
import { markup } from '../../ui/html.ts';
import { isWhite, sceneHex } from '../../core/color.ts';
import { effectRate } from '../../core/current.ts';
import { effectGlyphs, effectOptions } from '../../core/effects.ts';
import { hasOwnValues, lampValues } from '../../core/lamps.ts';
import { partValues } from '../../core/parts.ts';
import type { Effect, ParameterField, SceneId, SceneState } from '../../core/types.ts';
import { pixelText } from '../../ui/pixel-label.ts';
import { stopResizeWithin } from '../../ui/resize.ts';
import { observeScales } from '../../ui/scale-observer.ts';
import { sceneNumberLabel, shortcutLabel } from '../../ui/shortcut.ts';
import { showFader, sliderRow, zoneTicks } from '../../ui/slider.ts';
import { observeTabs, tabs } from '../../ui/tabs.ts';
import { observeTitle } from '../../ui/whole-pixel.ts';
import {
  type CardState,
  isDynamic,
  names,
  sceneNumbers,
  type ScreenName,
} from '../../state/store.ts';
import { cardFaders } from './faders.ts';
import { lampShortcut, maskShortcut, parameterShortcuts } from '../parameters.ts';
import { cursorLamp, editedLamp } from './mask.ts';
import { SCREENS } from './screens/model.ts';

function parameterSlider(id: SceneId, field: ParameterField): string {
  const spec = parameterShortcuts[field];
  return sliderRow({
    field,
    label: shortcutLabel(spec),
    scene: id,
    ariaLabel: `${names.get(id)!} ${spec.label}`,
    ticks: field === 'effect' ? zoneTicks(effectOptions.length) : '',
  });
}

function maskSlider(id: SceneId, lamps: number): string {
  return sliderRow({
    field: 'mask',
    label: shortcutLabel(maskShortcut),
    scene: id,
    ariaLabel: `${names.get(id)!} ${maskShortcut.label}`,
    ticks: zoneTicks(lamps),
  });
}

// Under MASK, in the empty VELOCITY slot: the LAMP mode toggle and the lamp it edits.
function lampRow(id: SceneId): string {
  return markup`<div class="slider-row control-placeholder lamp-row"><button type="button" class="slider-label lamp-mode" data-scene="${id}" data-key="lamp-mode" aria-pressed="false" aria-label="${names.get(
    id,
  )!} ${lampShortcut.label} mode">${shortcutLabel(lampShortcut)}</button><span class="slider-readout"><span class="slider-value lamp-target"></span></span></div>`;
}

function cardMarkup(id: SceneId, lamps: number): string {
  return markup`<div class="card-top"><div class="scene-heading"><button type="button" class="power scene-number" data-scene="${id}" data-key="power" aria-label="Toggle ${names.get(
    id,
  )!}" aria-pressed="false">${sceneNumberLabel(sceneNumbers.get(id)!)}</button><h2>${pixelText(names.get(id)!)}</h2></div></div>
    <div class="color-preview"><span class="preview-head"><span class="preview-caption">COLOR</span></span><span class="preview-hex"></span><span class="color-orb" aria-hidden="true"></span></div>
    <div class="screens">
      <div class="screen controls is-active" data-screen="ctrl">
        ${isDynamic(id) ? `${parameterSlider(id, 'effect')}${parameterSlider(id, 'velocity')}` : `${maskSlider(id, lamps)}${lampRow(id)}`}
        ${parameterSlider(id, 'hue')}
        ${parameterSlider(id, 'saturation')}
        ${parameterSlider(id, 'brightness')}
      </div>
      ${SCREENS.slice(1)
        .map(
          ({ name }) =>
            markup`<div class="screen screen-${name}" data-screen="${name}" inert></div>`,
        )
        .join('')}
    </div>
    <div class="card-foot">${tabs(SCREENS, 'ctrl', `${names.get(id)!} screens`)}
    <div class="scene-foot"><span class="scene-status"><span class="device-dot"></span><span class="device-status pixel-label"></span></span></div></div>`;
}

class SceneCardView {
  readonly element: HTMLElement;
  readonly power: HTMLButtonElement;
  readonly tabs: HTMLElement;
  // CTRL faders by field.
  readonly faders = new Map<string, HTMLInputElement>();
  readonly screens = new Map<ScreenName, HTMLElement>();
  readonly #hex: HTMLElement;
  readonly #orb: HTMLElement;
  readonly #status: HTMLElement;
  readonly #lampMode: HTMLButtonElement | null;
  readonly #lampTarget: HTMLElement | null;
  #glyph: Effect | undefined;

  constructor(
    readonly id: SceneId,
    lamps: number,
  ) {
    const element = (this.element = document.createElement('article'));
    element.className = 'scene-card';
    element.dataset.scene = id;
    element.innerHTML = cardMarkup(id, lamps);
    this.power = element.querySelector<HTMLButtonElement>('button.power')!;
    this.tabs = element.querySelector<HTMLElement>('.scene-tabs')!;
    this.#hex = element.querySelector<HTMLElement>('.preview-hex')!;
    this.#orb = element.querySelector<HTMLElement>('.color-orb')!;
    this.#status = element.querySelector<HTMLElement>('.device-status')!;
    this.#lampMode = element.querySelector<HTMLButtonElement>('button.lamp-mode');
    this.#lampTarget = element.querySelector<HTMLElement>('.lamp-target');
    element
      .querySelectorAll<HTMLInputElement>('.controls input[type=range]')
      .forEach((input) => this.faders.set(input.dataset.field!, input));
    element
      .querySelectorAll<HTMLElement>('.screen')
      .forEach((screen) => this.screens.set(screen.dataset.screen as ScreenName, screen));
  }

  // Appends the card and starts its whole-pixel observers.
  mount(parent: HTMLElement): void {
    parent.append(this.element);
    observeScales(this.element);
    observeTitle(this.element.querySelector<HTMLElement>('.card-top')!);
    observeTabs(this.tabs);
  }

  // Shows the scene's state (not the tab screens).
  update(state: SceneState, card: CardState): void {
    const { element } = this;
    const zigbee = !isDynamic(this.id);
    // In LAMP mode the square shows the edited lamp's colour.
    const lamp = zigbee ? editedLamp(state, card) : null;
    const part = partValues(state);
    const { hue, saturation } = lamp ? lampValues(state, lamp) : part;
    const color = sceneHex(zigbee, hue, saturation);
    element.classList.toggle('is-lamp-mode', lamp !== null);
    if (this.#lampMode && this.#lampTarget) {
      this.#lampMode.setAttribute('aria-pressed', String(lamp !== null));
      const device = cursorLamp(state, card);
      this.#lampTarget.textContent = lamp
        ? `${state.devices.indexOf(device) + 1}${hasOwnValues(state.lamps, device) ? ' OWN' : ''}`
        : '';
    }
    element.classList.toggle('is-off', !state.power);
    // Zigbee white: HUE is the colour temperature, its scale goes from cool to warm.
    element.classList.toggle('is-white', isWhite(zigbee, saturation));
    element.style.setProperty('--scene-color', color);
    this.#hex.textContent = color.toUpperCase();
    const activeEffect = isDynamic(this.id) && state.power ? part.effect : null;
    this.#orb.classList.toggle('is-animated', activeEffect !== null);
    this.#orb.style.setProperty(
      '--flicker-duration',
      `${(1 / effectRate(part.velocity)).toFixed(3)}s`,
    );
    if (activeEffect !== this.#glyph) {
      this.#glyph = activeEffect;
      this.#orb.innerHTML =
        activeEffect !== null
          ? markup`<svg class="effect-glyph" viewBox="0 0 12 12" aria-hidden="true"><path d="${effectGlyphs[activeEffect]}"/></svg>`
          : '';
    }
    this.power.setAttribute('aria-pressed', String(state.power));
    const context = { id: this.id, state, card };
    for (const spec of cardFaders) {
      const input = this.faders.get(spec.field);
      if (input) showFader(spec, input, context);
    }
    // eslint-disable-next-line @typescript-eslint/prefer-nullish-coalescing -- an empty error text must fall through to the status
    this.#status.textContent = state.error
      ? state.error
      : state.online
        ? state.pending
          ? 'UPDATING'
          : 'ONLINE'
        : 'OFFLINE';
    element.classList.toggle('is-offline', !state.online || Boolean(state.error));
  }
}

// The mounted cards, in scene order.
const cardViews = new Map<SceneId, SceneCardView>();
export const cardView = (id: SceneId): SceneCardView => cardViews.get(id)!;

export const sceneCardElement = (id: SceneId): HTMLElement => cardView(id).element;
export const scenePowerButton = (id: SceneId): HTMLButtonElement | undefined =>
  cardViews.get(id)?.power;
export const sceneFader = (id: SceneId, field: string): HTMLInputElement | undefined =>
  cardViews.get(id)?.faders.get(field);

export function mountSceneCard(root: HTMLElement, id: SceneId, deviceCount: number): void {
  const view = new SceneCardView(id, deviceCount);
  cardViews.set(id, view);
  view.mount(root);
}

export function clearSceneCards(root: HTMLElement): void {
  stopResizeWithin(root);
  root.replaceChildren();
  cardViews.clear();
}
