// Panel state: the setup from /api/config, the scenes' state from /api/state and the UI state of every card.
// Changes go through changeScene/touchScene, which announce them (state/events.ts).
import {
  type Action,
  EMPTY_LIBRARY,
  type SceneConfig,
  type SceneId,
  type SceneKind,
  type ScenePatch,
  type SceneState,
  type SetupConfig,
} from '../core/types.ts';
import { requireUniqueShortcuts, type ShortcutSpec } from '../ui/shortcut.ts';
import { emit } from './events.ts';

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

// Client-side state of one scene card.
export type CardState = {
  // The open tab screen.
  screen: ScreenName;
  // Fader positions that are not the scene's value: EFFECT and ACTION within their zone, the MASK cursor.
  positions: { effect?: number; mask?: number; action?: number };
  // The slot waiting for a second press, and its expiry.
  armed: Armed;
  armTimer: number;
  draft: Draft | null;
  // The SAVE name being typed.
  saveName: string;
  // The last markup of the open screen.
  markup: string | null;
};

export const store = {
  setup: null as SetupConfig | null,
  // Scene order from the config.
  ids: [] as SceneId[],
  states: null as Record<SceneId, SceneState> | null,
  library: EMPTY_LIBRARY,
  selectedSceneId: null as SceneId | null,
  brokerOnline: false,
};

export const scenes = new Map<SceneId, SceneConfig>();
// Numbers 01–09: the second digit is the shortcut.
export const sceneNumbers = new Map<SceneId, ShortcutSpec>();
// Names in caps.
export const names = new Map<SceneId, string>();
// When each scene field was last changed here: remote updates do not overwrite it for a second.
export const localEdit = new Map<string, number>();
// Scene fields whose fader the pointer holds: remote values never move them until it lets go.
export const heldFields = new Set<string>();
// The scene field a fader edits (MASK edits `active`).
export const faderField = (field: string): string => (field === 'mask' ? 'active' : field);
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
      armed: null,
      armTimer: 0,
      draft: null,
      saveName: '',
      markup: null,
    };
    cards.set(id, card);
  }
  return card;
}

export function applySetupConfig(config: SetupConfig): void {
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

// A change made here: shown at once and sent to the light server.
export function changeScene(id: SceneId, patch: ScenePatch): void {
  if (!store.states) return;
  Object.assign(store.states[id], patch);
  for (const key of Object.keys(patch)) localEdit.set(`${id}:${key}`, Date.now());
  emit('scene', id);
  emit('patch', { id, patch });
}

// Only the card's UI state changed (a fader position): drawn, not sent.
export const touchScene = (id: SceneId): void => emit('scene', id);
