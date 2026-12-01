import type { components } from './generated/schema.js';

// Panel data shapes. Scene IDs, names, kinds and devices come from the setup config (GET /api/config);
// the code knows only kinds.
export type Effect = 'solid' | 'rainbow' | 'pulse' | 'chase' | null;
export type SceneId = string;
type Schemas = components['schemas'];
export type SceneKind = Schemas['SceneConfig']['kind'];
// Older servers can include individual strip metadata.
export type SceneConfig = Schemas['SceneConfig'] & { strips?: { id: string; leds: number }[] };
export type PsuConfig = Schemas['PsuConfig'];
export type SetupConfig = Omit<Schemas['SetupConfig'], 'scenes'> & { scenes: SceneConfig[] };
export type Field =
  'power' | 'hue' | 'saturation' | 'brightness' | 'effect' | 'velocity' | 'active' | 'disabled';
export type ParameterField = Exclude<Field, 'power' | 'active' | 'disabled'>;
export type NumericField = Exclude<ParameterField, 'effect'>;
// UI controls use the known effects and send only editable fields.
export type SceneState = Omit<Schemas['SceneState'], 'effect'> & { effect: Effect };
export type ScenePatch = Partial<Pick<SceneState, Field>>;
type EditAck = { instance: string | null; revision: number; checked: boolean };
type LocalEdit = {
  version: number;
  value: ScenePatch[Field];
  changedAt: number;
  ack?: EditAck;
};
export type SceneEdits = Partial<Record<Field, LocalEdit>>;
export type PresetState = Schemas['PresetState'];
export type Preset = Schemas['PresetResponse'];
export type Action = Schemas['ScheduleEntry']['action'];
export type Library = Schemas['LibraryState'];
export const EMPTY_LIBRARY: Library = { slots: 8, presets: {}, schedule: {} };

// GET /api/state and WebSocket frames share a snapshot. Older servers can omit the library.
export type StateMessage = Pick<Schemas['StateResponse'], 'mqtt_connected'> & {
  zones: Record<SceneId, SceneState>;
  library?: Library;
  sync?: Schemas['StateSync'];
};
