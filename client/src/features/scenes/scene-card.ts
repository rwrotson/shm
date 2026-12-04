// Scene card: the header (number box = power button, title), the colour square, the screens (CTRL
// faders and the tab screens) and the foot (tabs, status). A view keeps its elements, so an update
// touches them directly.
import { markup } from '../../ui/html.ts';
import { isWhite, sceneHex } from '../../core/color.ts';
import { effectRate } from '../../core/current.ts';
import { effectGlyphs, effectOptions } from '../../core/effects.ts';
import { hasOwnValues, lampList, lampValues } from '../../core/lamps.ts';
import { partColumns, SCALE_BAR_GAP, SCALE_PITCH } from '../../core/scale.ts';
import { partNumbers, partOfDevice, partValues } from '../../core/parts.ts';
import type { Effect, ParameterField, SceneId, SceneState } from '../../core/types.ts';
import { pixelText } from '../../ui/pixel-label.ts';
import { onResize, stopResizeWithin } from '../../ui/resize.ts';
import { observeScales } from '../../ui/scale-observer.ts';
import { sceneNumberLabel, shortcutLabel } from '../../ui/shortcut.ts';
import { showFader, sliderRow, zoneTicks } from '../../ui/slider.ts';
import { observeTabs, tabs } from '../../ui/tabs.ts';
import { fitHex, observeTitle } from '../../ui/whole-pixel.ts';
import {
  type CardState,
  isDynamic,
  names,
  sceneNumbers,
  scenes,
  type ScreenName,
} from '../../state/store.ts';
import { cardFaders, faderKey } from './faders.ts';
import { lampShortcut, maskShortcut, parameterShortcuts, partLabels } from '../parameters.ts';
import { cursorLamp, editedLamp } from './mask.ts';
import { SCREENS } from './screens/model.ts';

// A scene's parts: the devices of each CTRL column (one column for a scene without subscenes).
const sceneParts = (id: SceneId): readonly (readonly string[])[] => scenes.get(id)!.subscenes;

// One fader row; with several parts `part` is the column and the label is the shortened one.
function parameterSlider(id: SceneId, field: ParameterField, part = 1, parts = 1): string {
  const spec = parameterShortcuts[field];
  return sliderRow({
    field,
    label: shortcutLabel(parts > 1 ? partLabels[field] : spec),
    scene: id,
    ariaLabel: `${names.get(id)!} ${spec.label}${parts > 1 ? ` PART ${part}` : ''}`,
    ticks: field === 'effect' ? zoneTicks(effectOptions.length) : '',
    part: parts > 1 ? part : undefined,
  });
}

// A CTRL row: the fader of every part side by side (the first row also carries the column headers).
function partRow(id: SceneId, field: ParameterField, header: boolean): string {
  const parts = sceneParts(id);
  const heads = header
    ? markup`<div class="part-heads" aria-hidden="true">${parts
        .map(
          (part, i) =>
            markup`<span class="part-head" data-part="${i + 1}">${pixelText(lampList(partNumbers(scenes.get(id)!.devices, part)))}</span>`,
        )
        .join('')}</div>`
    : '';
  return markup`<div class="part-row">${heads}${parts
    .map((_, i) => parameterSlider(id, field, i + 1, parts.length))
    .join('')}</div>`;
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
  const parted = sceneParts(id).length > 1;
  // One part: one full-width row per field. Several: a row of columns, the first with the headers.
  const row = (field: ParameterField, first: boolean): string =>
    parted ? partRow(id, field, first) : parameterSlider(id, field);
  const dynamic = isDynamic(id);
  return markup`<div class="card-top"><div class="scene-heading"><button type="button" class="power scene-number" data-scene="${id}" data-key="power" aria-label="Toggle ${names.get(
    id,
  )!}" aria-pressed="false">${sceneNumberLabel(sceneNumbers.get(id)!)}</button><h2>${pixelText(names.get(id)!)}</h2></div></div>
    <div class="color-preview"><span class="preview-head"><span class="preview-caption">COLOR</span></span><span class="preview-hex"></span>${
      parted
        ? markup`<span class="color-orbs">${sceneParts(id)
            .map(() => '<span class="color-orb" aria-hidden="true"></span>')
            .join('')}</span>`
        : '<span class="color-orb" aria-hidden="true"></span>'
    }</div>
    <div class="screens">
      <div class="screen controls is-active" data-screen="ctrl">
        ${dynamic ? `${row('effect', true)}${row('velocity', false)}` : `${maskSlider(id, lamps)}${lampRow(id)}`}
        ${row('hue', !dynamic)}
        ${row('saturation', false)}
        ${row('brightness', false)}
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

// The colour square, its effect glyph and the hex of one part.
type Swatch = { orb: HTMLElement; glyph: Effect | undefined };

class SceneCardView {
  readonly element: HTMLElement;
  readonly power: HTMLButtonElement;
  readonly tabs: HTMLElement;
  // CTRL faders by key (faderKey: the field, with the part number after the first column).
  readonly faders = new Map<string, HTMLInputElement>();
  readonly screens = new Map<ScreenName, HTMLElement>();
  readonly #hex: HTMLElement;
  readonly #swatches: Swatch[];
  readonly #status: HTMLElement;
  readonly #lampMode: HTMLButtonElement | null;
  readonly #lampTarget: HTMLElement | null;
  readonly #parts: number;
  // The column elements LAMP mode accents: the H/S/B rows and the header of each part.
  readonly #columns: { part: number; element: HTMLElement; lamp: boolean }[] = [];
  readonly #specs;

  constructor(
    readonly id: SceneId,
    lamps: number,
  ) {
    const element = (this.element = document.createElement('article'));
    element.className = 'scene-card';
    this.#parts = sceneParts(id).length;
    if (this.#parts > 1) element.classList.add('is-parted');
    element.dataset.scene = id;
    element.innerHTML = cardMarkup(id, lamps);
    this.power = element.querySelector<HTMLButtonElement>('button.power')!;
    this.tabs = element.querySelector<HTMLElement>('.scene-tabs')!;
    this.#hex = element.querySelector<HTMLElement>('.preview-hex')!;
    this.#swatches = [...element.querySelectorAll<HTMLElement>('.color-orb')].map((orb) => ({
      orb,
      glyph: undefined,
    }));
    this.#status = element.querySelector<HTMLElement>('.device-status')!;
    this.#lampMode = element.querySelector<HTMLButtonElement>('button.lamp-mode');
    this.#lampTarget = element.querySelector<HTMLElement>('.lamp-target');
    element.querySelectorAll<HTMLInputElement>('.controls input[type=range]').forEach((input) => {
      const part = Number(input.dataset.part ?? 1);
      this.faders.set(faderKey(input.dataset.field!, part), input);
      if (this.#parts > 1 && ['hue', 'saturation', 'brightness'].includes(input.dataset.field!))
        this.#columns.push({ part, element: input.parentElement!, lamp: true });
    });
    element
      .querySelectorAll<HTMLElement>('.part-head')
      .forEach((head) =>
        this.#columns.push({ part: Number(head.dataset.part), element: head, lamp: false }),
      );
    element
      .querySelectorAll<HTMLElement>('.screen')
      .forEach((screen) => this.screens.set(screen.dataset.screen as ScreenName, screen));
    this.#specs = cardFaders(this.#parts);
  }

  // Appends the card and starts its whole-pixel observers.
  mount(parent: HTMLElement): void {
    parent.append(this.element);
    observeScales(this.element);
    observeTitle(this.element.querySelector<HTMLElement>('.card-top')!);
    observeTabs(this.tabs);
    if (this.#parts > 1) this.#observeParts();
  }

  // Several parts: whole-pixel CTRL columns (partColumns) and a hex readout that shrinks to fit.
  #observeParts(): void {
    const controls = this.element.querySelector<HTMLElement>('.controls')!;
    onResize(controls, (entry) => {
      const { bars, gap } = partColumns(entry.contentRect.width, this.#parts);
      const track = `${bars * SCALE_PITCH - SCALE_BAR_GAP}px`;
      controls.style.setProperty('--part-columns', Array(this.#parts).fill(track).join(' '));
      controls.style.setProperty('--part-gap', `${gap}px`);
    });
    const fit = (): void => fitHex(this.#hex);
    onResize(this.element.querySelector<HTMLElement>('.color-preview')!, fit);
    void document.fonts.ready.then(fit);
  }

  // Shows the scene's state (not the tab screens).
  update(state: SceneState, card: CardState): void {
    const { element } = this;
    const zigbee = !isDynamic(this.id);
    // In LAMP mode the part of the edited lamp shows the lamp's colour.
    const lamp = zigbee ? editedLamp(state, card) : null;
    const lampPart = lamp ? partOfDevice(sceneParts(this.id), lamp) : 0;
    const colors = this.#swatches.map(({ orb }, i) => {
      const values = partValues(state, i + 1);
      const shown = lamp && lampPart === i + 1 ? lampValues(state, lamp, i + 1) : values;
      return { orb, values, ...shown, white: isWhite(zigbee, shown.saturation) };
    });
    const first = colors[0];
    const color = sceneHex(zigbee, first.hue, first.saturation);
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
    if (this.#parts === 1) element.classList.toggle('is-white', first.white);
    element.style.setProperty('--scene-color', color);
    // The hex readout lists every part's colour; each square keeps its own.
    const hexes = colors.map((part) => sceneHex(zigbee, part.hue, part.saturation).toUpperCase());
    const hexText = hexes.join('/');
    if (this.#hex.textContent !== hexText) {
      const length = this.#hex.textContent.length;
      this.#hex.textContent = hexText;
      if (length !== hexText.length) fitHex(this.#hex);
    }
    for (const [i, swatch] of this.#swatches.entries()) {
      const part = colors[i];
      const activeEffect = !zigbee && state.power ? part.values.effect : null;
      const { orb } = swatch;
      if (this.#parts > 1) orb.style.setProperty('--scene-color', hexes[i]);
      orb.classList.toggle('is-animated', activeEffect !== null);
      orb.style.setProperty(
        '--flicker-duration',
        `${(1 / effectRate(part.values.velocity)).toFixed(3)}s`,
      );
      if (activeEffect !== swatch.glyph) {
        swatch.glyph = activeEffect;
        orb.innerHTML =
          activeEffect !== null
            ? markup`<svg class="effect-glyph" viewBox="0 0 12 12" aria-hidden="true"><path d="${effectGlyphs[activeEffect]}"/></svg>`
            : '';
      }
    }
    for (const column of this.#columns) {
      column.element.classList.toggle('is-lamp-part', lamp !== null && column.part === lampPart);
      if (column.lamp)
        column.element.classList.toggle('is-white', colors[column.part - 1]?.white ?? false);
    }
    this.power.setAttribute('aria-pressed', String(state.power));
    const context = { id: this.id, state, card };
    for (const spec of this.#specs) {
      const input = this.faders.get(faderKey(spec.field, spec.part));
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
// A CTRL fader; a part the scene does not have falls back to the first column.
export const sceneFader = (id: SceneId, field: string, part = 1): HTMLInputElement | undefined => {
  const { faders } = cardViews.get(id) ?? {};
  return faders?.get(faderKey(field, part)) ?? faders?.get(field);
};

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
