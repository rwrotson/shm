// CONF: the scene's setup. Every edit is a setup request (net/setup.ts): the server rebuilds and the
// panel redraws from the new config. A Zigbee scene has its NAME, its lamps (ON/OFF = disabled at
// runtime, move, DEL) and a picker for adding free lamps; a strip scene has its NAME, strips with their
// LED counts, the current limit and whether the PSU feeds it. Both end with the scene's column (< >) and
// DELETE SCENE.
import { markup } from '../../../ui/html.ts';
import type { SceneConfig, SceneState, StripSceneConfig } from '../../../core/types.ts';
import { cycleDevicePart, partOfDevice } from '../../../core/parts.ts';
import { pixelText } from '../../../ui/pixel-label.ts';
import { hint, rowButton, rowCell, rowLine } from '../../../ui/list-row.ts';
import {
  cardState,
  changeScene,
  type CardState,
  type Picker,
  store,
} from '../../../state/store.ts';
import { deleteScene, editScene, loadDevices, orderScenes } from '../../../net/setup.ts';
import { notify } from '../../../ui/toast.ts';
import { slotLabel } from './model.ts';
import { disarm } from './slots.ts';
import { type ScreenContext, type ScreenModule, showMarkup } from './screen.ts';

const ARM_MS = 4000;
const NAME_LENGTH = 24;
const NEW_STRIP_LEDS = 60;

const nameRow = (): string =>
  markup`<label class="list-row name-row">${rowCell('row-index', 'NAME')}` +
  markup`<input class="name-input" data-key="conf-name" data-action="rename" maxlength="${NAME_LENGTH}" spellcheck="false" autocomplete="off" aria-label="SCENE NAME"></label>`;

const textButton = (
  key: string,
  action: string,
  label: string,
  text: string,
  attrs: Record<string, string | number | boolean>,
  disabled = false,
): string =>
  rowButton({
    className: 'list-row row-button',
    key,
    action,
    attrs: { ...attrs, 'aria-label': label },
    disabled,
    content: pixelText(text),
  });

// The device's part (P1..P3); a press moves it to the next one.
const partButton = (device: string, part: number, number: number): string =>
  textButton(`part:${device}`, 'part', `DEVICE ${number} PART ${part}, NEXT PART`, `P${part}`, {
    'data-device': device,
  });

const isArmed = (card: CardState, index: number): boolean =>
  card.armed?.action === 'delete' && card.armed.slot === index + 1;

function lampRow(
  device: string,
  i: number,
  count: number,
  state: Pick<SceneState, 'disabled'>,
  card: CardState,
  part: number,
): string {
  const off = state.disabled.includes(device);
  const armed = isArmed(card, i);
  const attrs = { 'data-device': device };
  const toggle = rowButton({
    className: `list-row device-row${off ? ' is-disabled' : ''}${armed ? ' is-armed' : ''}`,
    key: `device:${device}`,
    action: 'device',
    attrs: {
      ...attrs,
      'aria-pressed': !off,
      'aria-label': `LAMP ${i + 1} ${device} ${off ? 'DISABLED' : 'ENABLED'}`,
    },
    content: `${rowCell('row-index', slotLabel(i + 1))}${rowCell('row-name', armed ? 'DELETE?' : device.toUpperCase())}`,
  });
  return rowLine(
    toggle +
      partButton(device, part, i + 1) +
      textButton(`up:${device}`, 'up', `MOVE LAMP ${i + 1} UP`, 'UP', attrs, i === 0) +
      textButton(
        `down:${device}`,
        'down',
        `MOVE LAMP ${i + 1} DOWN`,
        'DN',
        attrs,
        i === count - 1,
      ) +
      textButton(`del:${device}`, 'remove', `DELETE LAMP ${i + 1}`, 'DEL', attrs),
  );
}

const addRow = (key: string, action: string, label: string): string =>
  rowLine(
    rowButton({
      className: 'list-row add-row',
      key,
      action,
      attrs: { 'aria-label': label },
      content: rowCell('row-name', `+ ${label}`),
    }),
  );

// The scene's column: its place among the scenes with < > to move it, and DELETE SCENE (two presses).
function sceneRows(id: string, card: CardState): string {
  const index = store.ids.indexOf(id);
  const last = store.ids.length - 1;
  const armed = isArmed(card, -1);
  const order = rowLine(
    markup`<div class="list-row device-row is-static">${rowCell('row-index', 'COLUMN')}${rowCell('row-value', `${String(index + 1)}/${String(store.ids.length)}`)}</div>` +
      textButton('scene-left', 'scene-left', 'MOVE SCENE LEFT', '<', {}, index <= 0) +
      textButton('scene-right', 'scene-right', 'MOVE SCENE RIGHT', '>', {}, index >= last),
  );
  const remove = rowLine(
    rowButton({
      className: `list-row device-row${armed ? ' is-armed' : ''}`,
      key: 'scene-delete',
      action: 'scene-delete',
      attrs: { 'aria-label': 'DELETE SCENE' },
      disabled: last === 0,
      content: rowCell('row-name', armed ? 'DELETE?' : 'DELETE SCENE'),
    }),
  );
  return order + remove;
}

function zigbeeMarkup(
  scene: SceneConfig,
  state: Pick<SceneState, 'disabled'>,
  card: CardState,
): string {
  const lamps = scene.devices.map((device, i) =>
    lampRow(device, i, scene.devices.length, state, card, partOfDevice(scene.subscenes, device)),
  );
  return `${nameRow()}${lamps.join('')}${addRow('add', 'add', 'ADD')}${sceneRows(scene.id, card)}`;
}

function stripRow(
  strip: StripSceneConfig['strips'][number],
  i: number,
  card: CardState,
  part: number,
): string {
  const armed = isArmed(card, i);
  return rowLine(
    markup`<div class="list-row device-row${armed ? ' is-armed' : ''}">${rowCell('row-index', slotLabel(i + 1))}` +
      `${rowCell('row-name', armed ? 'DELETE?' : strip.id.toUpperCase())}` +
      markup`<input class="name-input num-input" data-key="leds:${strip.id}" data-action="leds" data-strip="${strip.id}" value="${strip.leds}" inputmode="numeric" maxlength="5" spellcheck="false" autocomplete="off" aria-label="STRIP ${i + 1} LED COUNT">` +
      `</div>` +
      partButton(strip.id, part, i + 1) +
      textButton(`del:${strip.id}`, 'remove', `DELETE STRIP ${i + 1}`, 'DEL', {
        'data-strip': strip.id,
      }),
  );
}

function stripMarkup(scene: StripSceneConfig, card: CardState): string {
  const psu = store.setup?.psu;
  const fed = psu?.scenes.includes(scene.id) ?? false;
  const limit =
    markup`<label class="list-row name-row">${rowCell('row-index', 'LIMIT MA')}` +
    markup`<input class="name-input num-input" data-key="limit" data-action="limit" value="${scene.current_limit_ma ?? ''}" placeholder="NONE" inputmode="numeric" maxlength="6" spellcheck="false" autocomplete="off" aria-label="CURRENT LIMIT MA"></label>`;
  const supply = psu
    ? rowLine(
        rowButton({
          className: `list-row device-row${fed ? '' : ' is-disabled'}`,
          key: 'psu',
          action: 'psu',
          attrs: { 'aria-pressed': fed, 'aria-label': `PSU ${fed ? 'ON' : 'OFF'}` },
          content: `${rowCell('row-index', 'PSU')}${rowCell('row-value', fed ? 'ON' : 'OFF')}`,
        }),
      )
    : '';
  const strips = scene.strips.map((strip, i) =>
    stripRow(strip, i, card, partOfDevice(scene.subscenes, strip.id)),
  );
  return `${nameRow()}${strips.join('')}${addRow('add', 'add', 'STRIP')}<div class="row-line">${limit}</div>${supply}${sceneRows(scene.id, card)}`;
}

function pickerMarkup(devices: Picker): string {
  const free = devices.devices?.filter((device) => device.scene === null);
  const back = rowLine(textButton('back', 'back', 'BACK', 'BACK', {}));
  if (!free) return `${back}${hint(devices.message)}`;
  if (!free.length) return `${back}${hint('NO FREE LAMPS')}`;
  const rows = free.map((device) =>
    rowLine(
      rowButton({
        className: 'list-row device-row',
        key: `pick:${device.name}`,
        action: 'pick',
        attrs: {
          'data-device': device.name,
          'aria-label': `ADD LAMP ${device.name}${device.model ? ` ${device.model}` : ''}`,
        },
        content: `${rowCell('row-name', device.name.toUpperCase())}${device.model ? rowCell('row-value', device.model.toUpperCase()) : ''}`,
      }),
    ),
  );
  return `${back}${rows.join('')}`;
}

function confMarkup(context: ScreenContext): string {
  const { scene, state, card } = context;
  if (card.picker) return pickerMarkup(card.picker);
  return scene.kind === 'zigbee' ? zigbeeMarkup(scene, state, card) : stripMarkup(scene, card);
}

// A second press confirms a delete (index -1: the scene); an unconfirmed one expires.
function arm(context: ScreenContext, index: number): void {
  const { card } = context;
  card.armed = { action: 'delete', slot: index + 1 };
  clearTimeout(card.armTimer);
  card.armTimer = setTimeout(() => {
    disarm(card);
    context.redraw();
  }, ARM_MS);
  context.redraw();
}

const lampsOf = (scene: SceneConfig): string[] => (scene.kind === 'zigbee' ? scene.devices : []);
const stripsOf = (scene: SceneConfig): StripSceneConfig['strips'] =>
  scene.kind === 'strip' ? scene.strips : [];

async function move(
  button: HTMLElement,
  { id, scene }: ScreenContext,
  step: number,
): Promise<void> {
  const lamps = [...lampsOf(scene)];
  const from = lamps.indexOf(button.dataset.device!);
  const to = from + step;
  if (from < 0 || to < 0 || to >= lamps.length) return;
  [lamps[from], lamps[to]] = [lamps[to], lamps[from]];
  await editScene(id, { lamps }, `lamp ${String(from + 1)}>${String(to + 1)}`);
}

async function moveScene({ id }: ScreenContext, step: number): Promise<void> {
  const ids = [...store.ids];
  const from = ids.indexOf(id);
  const to = from + step;
  if (from < 0 || to < 0 || to >= ids.length) return;
  [ids[from], ids[to]] = [ids[to], ids[from]];
  await orderScenes(ids, id);
}

// Fetches the free lamps of the bridge for the picker.
async function openPicker(context: ScreenContext): Promise<void> {
  const { id, card } = context;
  const picker: Picker = { devices: null, message: 'LOADING...' };
  card.picker = picker;
  context.redraw();
  focusKey(context, 'back');
  const result = await loadDevices(() => card.picker === picker && cardState(id) === card);
  if (card.picker !== picker) return;
  if (result.ok) picker.devices = result.devices;
  else picker.message = result.message.toUpperCase();
  context.redraw();
}

// The screen redraws and the control that opened or closed the picker is gone: focus its counterpart.
function focusKey({ element }: ScreenContext, key: string): void {
  element
    .querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`)
    ?.focus({ preventScroll: true });
}

function closePicker(context: ScreenContext): void {
  context.card.picker = null;
  context.redraw();
  focusKey(context, 'add');
}

// A numeric field: the digits typed, else null.
const count = (value: string): number | null => (/^\d+$/.test(value.trim()) ? Number(value) : null);

export const conf: ScreenModule = {
  render: (context) =>
    showMarkup(context, confMarkup(context), (element) => {
      const name = element.querySelector<HTMLInputElement>('[data-action="rename"]');
      if (name) name.value = context.card.confName ?? context.scene.name;
    }),
  actions: {
    // A disabled lamp gets no commands and is never lit by MASK.
    device: (button, { id, state }) => {
      const device = button.dataset.device!;
      const disabled = state.disabled.includes(device)
        ? state.disabled.filter((item) => item !== device)
        : [...state.disabled, device];
      changeScene(id, { disabled: state.devices.filter((item) => disabled.includes(item)) });
    },
    // The device takes the next part (P1>P2>P3>P1); the parts are compacted and sent as `subscenes`.
    part: async (button, { id, scene }) => {
      const device = button.dataset.device ?? button.dataset.strip!;
      const parts = cycleDevicePart(scene.subscenes, scene.devices, device);
      const from = partOfDevice(scene.subscenes, device);
      const to = partOfDevice(parts, device);
      if (from === to && parts.length === scene.subscenes.length) return;
      await editScene(id, { subscenes: parts }, `part ${device} P${String(from)}>P${String(to)}`);
    },
    up: (button, context) => move(button, context, -1),
    down: (button, context) => move(button, context, 1),
    remove: async (button, context) => {
      const { id, scene, card } = context;
      const lamps = lampsOf(scene);
      const strips = stripsOf(scene);
      const index =
        scene.kind === 'zigbee'
          ? lamps.indexOf(button.dataset.device!)
          : strips.findIndex((strip) => strip.id === button.dataset.strip);
      if (index < 0) return;
      if (!isArmed(card, index)) return arm(context, index);
      disarm(card);
      if (scene.kind === 'zigbee')
        await editScene(
          id,
          { lamps: lamps.filter((_, i) => i !== index) },
          `lamp-${slotLabel(index + 1)}`,
        );
      else
        await editScene(
          id,
          { strips: strips.filter((_, i) => i !== index) },
          `strip-${slotLabel(index + 1)}`,
        );
    },
    add: async (_button, context) => {
      const { id, scene } = context;
      if (scene.kind === 'zigbee') return openPicker(context);
      const taken = new Set(scene.strips.map((strip) => strip.id));
      let n = scene.strips.length + 1;
      while (taken.has(`${id}_${n}`)) n++;
      await editScene(
        id,
        { strips: [...scene.strips, { id: `${id}_${n}`, leds: NEW_STRIP_LEDS }] },
        `strip+${slotLabel(scene.strips.length + 1)}`,
      );
    },
    pick: async (button, context) => {
      const { id, scene } = context;
      closePicker(context);
      await editScene(
        id,
        { lamps: [...lampsOf(scene), button.dataset.device!] },
        `lamp+${slotLabel(lampsOf(scene).length + 1)}`,
      );
    },
    back: (_button, context) => closePicker(context),
    // The column moves one place; the rebuilt panel keeps this CONF open on the scene.
    'scene-left': (_button, context) => moveScene(context, -1),
    'scene-right': (_button, context) => moveScene(context, 1),
    'scene-delete': async (_button, context) => {
      if (!isArmed(context.card, -1)) return arm(context, -1);
      disarm(context.card);
      await deleteScene(context.id);
    },
    // The NAME field commits on Enter or when it loses focus.
    rename: async (button, context) => {
      const { id, scene, card } = context;
      const name = (button as HTMLInputElement).value.trim();
      if (!name) {
        card.confName = null;
        card.markup = null;
        return context.redraw();
      }
      if (name === scene.name) return;
      await editScene(id, { name }, `name=${name.toUpperCase()}`);
    },
    leds: async (button, context) => {
      const { id, scene } = context;
      const leds = count((button as HTMLInputElement).value);
      const strips = stripsOf(scene);
      const current = strips.find((strip) => strip.id === button.dataset.strip);
      if (leds === null || !current) {
        notify('LED COUNT: DIGITS ONLY');
        context.card.markup = null;
        return context.redraw();
      }
      if (leds === current.leds) return;
      await editScene(
        id,
        { strips: strips.map((strip) => (strip === current ? { ...strip, leds } : strip)) },
        `strip=${slotLabel(strips.indexOf(current) + 1)} leds=${String(leds)}`,
      );
    },
    limit: async (button, context) => {
      const { id, scene } = context;
      const text = (button as HTMLInputElement).value.trim();
      const limit = text ? count(text) : null;
      const current = scene.kind === 'strip' ? scene.current_limit_ma : null;
      if (text && limit === null) {
        notify('LIMIT: DIGITS ONLY');
        context.card.markup = null;
        return context.redraw();
      }
      if (limit === current) return;
      await editScene(
        id,
        { current_limit_ma: limit },
        `limit=${limit === null ? 'NONE' : String(limit)}`,
      );
    },
    // Whether the power supply feeds the strip scene.
    psu: async (_button, { id }) => {
      const fed = store.setup?.psu?.scenes.includes(id) ?? false;
      await editScene(id, { psu: !fed }, `psu=${fed ? 'OFF' : 'ON'}`);
    },
  },
  // Esc leaves the lamp picker first.
  escape: (context) => {
    if (!context.card.picker) return false;
    closePicker(context);
    return true;
  },
};
