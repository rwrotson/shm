// Panel state: the setup from /api/config, the scenes' state from /api/state and the UI state of every card.
// Changes go through changeScene/touchScene, which announce them (state/events.ts).
import {
  type Action,
  EMPTY_LIBRARY,
  type DeviceInfo,
  type Field,
  type SceneChange,
  type SceneEdits,
  type SceneConfig,
  type SceneId,
  type SceneKind,
  type SceneState,
  type SetupConfig,
} from '../core/types.ts';
import { fieldValue, withField } from '../core/parts.ts';
import { requireUniqueShortcuts, type ShortcutSpec } from '../ui/shortcut.ts';
import { emit, type MutationTarget } from './events.ts';

export type ScreenName = 'ctrl' | 'save' | 'load' | 'conf' | 'time';
// A pending second press: overwrite or delete a slot.
export type Armed = { action: 'save' | 'delete'; slot: number } | null;
// The TIME entry being edited.
export type Draft = {
  id: string | null;
  hour: number;
  minute: number;
  days: number[];
  action: Action;
  enabled: boolean;
};

// The CONF lamp picker: the free lights once the bridge answered, else a message while it is waited for.
export type Picker = { devices: DeviceInfo[] | null; message: string };

// The NEW draft: the name being typed and the kind chosen.
export type NewScene = { name: string; kind: SceneKind };

// The server's limit of scenes: the panel numbers them 1–9.
export const MAX_SCENES = 9;

// The panel's limit for scene names; the server sets none.
export const SCENE_NAME_LENGTH = 24;

// Client-side state of one scene card.
export type CardState = {
  // The open tab screen.
  screen: ScreenName;
  // Fader positions that are not the scene's value: EFFECT (by part number) and ACTION within their
  // zone, the MASK cursor.
  positions: { effect?: Partial<Record<number, number>>; mask?: number; action?: number };
  // LAMP mode (Zigbee): HUE, SATURATION and BRIGHTNESS edit the lamp under the MASK cursor.
  lampMode: boolean;
  // The slot waiting for a second press, and its expiry.
  armed: Armed;
  armTimer: ReturnType<typeof setTimeout> | undefined;
  draft: Draft | null;
  // The SAVE name being typed and its input revision.
  saveName: string;
  saveNameRevision: number;
  // The CONF name being typed (null: the scene's name).
  confName: string | null;
  // The CONF lamp picker when open.
  picker: Picker | null;
  // The last markup of the open screen.
  markup: string | null;
};

export const store = {
  setup: null as SetupConfig | null,
  // Scene order from the config.
  ids: [] as SceneId[],
  states: null as Record<SceneId, SceneState> | null,
  serverStates: null as Record<SceneId, SceneState> | null,
  mutationTarget: null as MutationTarget | null,
  library: EMPTY_LIBRARY,
  selectedSceneId: null as SceneId | null,
  brokerOnline: false,
  // The tab screens open when the setup was replaced, to reopen them on the rebuilt cards.
  carriedScreens: new Map<SceneId, ScreenName>(),
  // The scene just created: its CONF opens once the rebuilt cards exist.
  openScene: null as SceneId | null,
  // The NEW draft card while it is open (client only, never sent until CREATE).
  newScene: null as NewScene | null,
};

export const scenes = new Map<SceneId, SceneConfig>();
// Numbers 01–09: the second digit is the shortcut.
export const sceneNumbers = new Map<SceneId, ShortcutSpec>();
// Names in caps.
export const names = new Map<SceneId, string>();
export const LOCAL_EDIT_MS = 1000;
export const localEdits = new Map<SceneId, SceneEdits>();
let version = 0;
export const heldFields = new Set<string>();
export const releasedFields = new Map<string, number>();

export function releaseFaders(): void {
  if (!heldFields.size) return;
  for (const key of heldFields) releasedFields.set(key, Date.now() + LOCAL_EDIT_MS);
  heldFields.clear();
  emit('release', undefined);
}

const cards = new Map<SceneId, CardState>();

// Strip scenes take effects and Velocity; Zigbee scenes have MASK.
export const isDynamic = (id: SceneId): boolean => scenes.get(id)?.kind === 'strip';
export const firstOfKind = (kind: SceneKind): SceneId | undefined =>
  store.ids.find((id) => scenes.get(id)!.kind === kind);

export function cardState(id: SceneId): CardState {
  let card = cards.get(id);
  if (!card) {
    card = {
      screen: 'ctrl',
      positions: {},
      lampMode: false,
      armed: null,
      armTimer: undefined,
      draft: null,
      saveName: '',
      saveNameRevision: 0,
      confName: null,
      picker: null,
      markup: null,
    };
    cards.set(id, card);
  }
  return card;
}

export function applySetupConfig(config: SetupConfig): void {
  store.states = null;
  store.serverStates = null;
  store.mutationTarget = null;
  store.selectedSceneId = null;
  store.carriedScreens = new Map(
    [...cards].flatMap(([id, card]) =>
      card.screen === 'ctrl' ? [] : [[id, card.screen] as const],
    ),
  );
  for (const card of cards.values()) clearTimeout(card.armTimer);
  cards.clear();
  localEdits.clear();
  heldFields.clear();
  releasedFields.clear();
  scenes.clear();
  sceneNumbers.clear();
  names.clear();
  store.setup = config;
  store.ids = config.scenes.map((scene) => scene.id);
  config.scenes.forEach((scene, i) => {
    scenes.set(scene.id, scene);
    sceneNumbers.set(scene.id, { label: `0${i + 1}`, underlineIndex: 1 });
    names.set(scene.id, scene.name.toUpperCase());
  });
  requireUniqueShortcuts(
    store.ids.map((id) => sceneNumbers.get(id)!),
    'Scene',
  );
}

// The edit keys of a scene that are edited, held or just released here.
function localKeys(id: SceneId, edits: SceneEdits | undefined): Set<Field> {
  const keys = new Set(Object.keys(edits ?? {}) as Field[]);
  const prefix = `${id}:`;
  for (const key of [...heldFields, ...releasedFields.keys()]) {
    if (key.startsWith(prefix)) keys.add(key.slice(prefix.length) as Field);
  }
  return keys;
}

export function visibleScene(id: SceneId): SceneState {
  let state = { ...store.serverStates![id] };
  const current = store.states?.[id];
  const edits = localEdits.get(id);
  for (const field of localKeys(id, edits)) {
    const edit = edits?.[field];
    const key = `${id}:${field}`;
    if (edit) state = withField(state, field, edit.value);
    else if (current && (heldFields.has(key) || releasedFields.has(key))) {
      state = withField(state, field, fieldValue(current, field));
    }
  }
  state.active = state.active.filter((device) => !state.disabled.includes(device));
  return state;
}

// A change made here: shown at once and sent to the light server.
export function changeScene(id: SceneId, patch: SceneChange): void {
  const target = store.mutationTarget;
  if (!target || !store.states || !scenes.has(id)) return;
  const edits: SceneEdits = {};
  const changedAt = Date.now();
  version += 1;
  for (const field of Object.keys(patch) as Field[]) {
    edits[field] = { version, value: patch[field], changedAt };
  }
  localEdits.set(id, { ...localEdits.get(id), ...edits });
  store.states[id] = visibleScene(id);
  emit('scene', id);
  emit('patch', { id, edits, target });
}

// Only the card's UI state changed (a fader position): drawn, not sent.
export const touchScene = (id: SceneId): void => emit('scene', id);
