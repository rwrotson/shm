// SAVE and LOAD: one row per preset slot. SAVE stores the scene into a slot (a filled one asks for a
// second press) and deletes slots; LOAD applies one.
import { markup } from '../../../ui/html.ts';
import { sceneHex } from '../../../core/color.ts';
import type { components } from '../../../core/generated/schema.js';
import type { Library, Preset, PresetState, SceneState } from '../../../core/types.ts';
import { pixelText } from '../../../ui/pixel-label.ts';
import { rowButton, rowCell, rowLine, swatch } from '../../../ui/list-row.ts';
import { request } from '../../../net/library.ts';
import { type Armed, type CardState, isDynamic } from '../../../state/store.ts';
import { slotLabel } from './model.ts';
import { type ScreenContext, type ScreenModule, showMarkup } from './screen.ts';

const ARM_MS = 4000;
// The swatch shows device 1: the preset lists its devices in scene order.
const presetColor = (zigbee: boolean, state: PresetState): string => {
  const first = Object.values(state.devices)[0];
  return sceneHex(zigbee, first?.hue ?? 0, first?.saturation ?? 0);
};

function slotRow(
  slot: number,
  preset: Preset | undefined,
  options: { screen: 'save' | 'load'; loaded: boolean; armed: Armed; zigbee: boolean },
): string {
  const armed = options.armed?.slot === slot ? options.armed.action : null;
  const name =
    armed === 'save'
      ? 'OVERWRITE?'
      : armed === 'delete'
        ? 'DELETE?'
        : preset
          ? (preset.name ?? presetColor(options.zigbee, preset.state).slice(1).toUpperCase())
          : 'EMPTY';
  const classes = [
    'list-row',
    'slot-row',
    preset ? 'is-filled' : 'is-empty',
    options.loaded ? 'is-loaded' : '',
    armed ? 'is-armed' : '',
  ]
    .filter(Boolean)
    .join(' ');
  const label = `${options.screen.toUpperCase()} SLOT ${slotLabel(slot)}${preset?.name ? ` ${preset.name}` : preset ? '' : ' EMPTY'}`;
  const main = rowButton({
    className: classes,
    key: `slot:${slot}`,
    action: options.screen,
    attrs: { 'data-slot': slot, 'aria-label': label },
    disabled: options.screen === 'load' && !preset,
    content: `${rowCell('row-index', slotLabel(slot))}${rowCell('row-name', name)}${preset ? swatch(presetColor(options.zigbee, preset.state)) : ''}`,
  });
  const remove =
    options.screen === 'save' && preset
      ? rowButton({
          className: 'list-row row-button',
          key: `del:${slot}`,
          action: 'delete',
          attrs: { 'data-slot': slot, 'aria-label': `DELETE SLOT ${slotLabel(slot)}` },
          content: pixelText('DEL'),
        })
      : '';
  return rowLine(`${main}${remove}`);
}

function saveMarkup(library: Library, sceneId: string, armed: Armed): string {
  const presets = library.presets[sceneId] ?? {};
  const slots = Array.from({ length: library.slots }, (_, i) =>
    slotRow(i + 1, presets[i + 1], {
      screen: 'save',
      loaded: false,
      armed,
      zigbee: !isDynamic(sceneId),
    }),
  ).join('');
  return (
    markup`<label class="list-row name-row">${rowCell('row-index', 'NAME')}` +
    markup`<input class="name-input" data-key="name" maxlength="${library.name_length}" spellcheck="false" autocomplete="off" aria-label="PRESET NAME" placeholder="OPTIONAL"></label>${slots}`
  );
}

function loadMarkup(library: Library, sceneId: string, state: Pick<SceneState, 'preset'>): string {
  const presets = library.presets[sceneId] ?? {};
  return Array.from({ length: library.slots }, (_, i) =>
    slotRow(i + 1, presets[i + 1], {
      screen: 'load',
      loaded: state.preset === i + 1,
      armed: null,
      zigbee: !isDynamic(sceneId),
    }),
  ).join('');
}

export function disarm(card: CardState): void {
  card.armed = null;
  clearTimeout(card.armTimer);
}

// Asks for a second press; an unconfirmed overwrite or delete (slots and CONF) expires.
export function arm(context: ScreenContext, armed: Armed): void {
  const { card } = context;
  card.armed = armed;
  clearTimeout(card.armTimer);
  card.armTimer = setTimeout(() => {
    disarm(card);
    context.redraw();
  }, ARM_MS);
  context.redraw();
}

const isArmed = (card: CardState, action: 'save' | 'delete', slot: number): boolean =>
  card.armed?.action === action && card.armed.slot === slot;

export const save: ScreenModule = {
  render: (context) =>
    showMarkup(context, saveMarkup(context.library, context.id, context.card.armed), (element) => {
      element.querySelector<HTMLInputElement>('.name-input')!.value = context.card.saveName;
    }),
  actions: {
    // An empty slot saves at once; a filled one asks for a second press.
    save: async (button, context) => {
      const { id, card, library, element } = context;
      const slot = Number(button.dataset.slot);
      if (library.presets[id]?.[slot] !== undefined && !isArmed(card, 'save', slot))
        return arm(context, { action: 'save', slot });
      disarm(card);
      const nameRevision = card.saveNameRevision;
      const name = card.saveName.trim().toUpperCase() || null;
      const saved = await request(
        id,
        'PUT',
        `/presets/${slot}`,
        { name } satisfies components['schemas']['PresetSave'],
        `save=${slotLabel(slot)}${name ? ` ${name}` : ''}`,
        { ordered: true },
      );
      if (!saved || card.saveNameRevision !== nameRevision) return;
      card.saveName = '';
      // The state reload may have replaced the input while the save was pending.
      element.querySelector<HTMLInputElement>('.name-input')!.value = '';
    },
    delete: async (button, context) => {
      const slot = Number(button.dataset.slot);
      if (!isArmed(context.card, 'delete', slot)) return arm(context, { action: 'delete', slot });
      disarm(context.card);
      await request(context.id, 'DELETE', `/presets/${slot}`, undefined, `del=${slotLabel(slot)}`, {
        ordered: true,
      });
    },
  },
};

export const load: ScreenModule = {
  render: (context) => showMarkup(context, loadMarkup(context.library, context.id, context.state)),
  actions: {
    load: async (button, { id }) => {
      const slot = Number(button.dataset.slot);
      await request(id, 'POST', `/presets/${slot}/load`, undefined, `load=${slotLabel(slot)}`, {
        ordered: true,
      });
    },
  },
};
