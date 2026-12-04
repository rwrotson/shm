import type { components } from './generated/schema.js';

// Panel data shapes. Scene IDs, names, kinds and devices come from the setup config (GET /api/config);
// the code knows only kinds.
export type SceneId = string;
type Schemas = components['schemas'];
export type SetupConfig = Schemas['SetupConfig'];
export type SceneConfig = SetupConfig['scenes'][number];
export type StripSceneConfig = Schemas['StripSceneConfig'];
export type SceneEdit = Schemas['SceneEdit'];
export type DeviceInfo = Schemas['DeviceInfo'];
export type SceneKind = SceneConfig['kind'];
export type PsuConfig = Schemas['PsuConfig'];
export type Field =
  | 'power'
  | 'hue'
  | 'saturation'
  | 'brightness'
  | 'effect'
  | 'velocity'
  | 'active'
  | 'disabled'
  | 'lamps';
export type ParameterField = Exclude<Field, 'power' | 'active' | 'disabled' | 'lamps'>;
// The fields a lamp of a Zigbee scene may set for itself.
export type LampField = 'hue' | 'saturation' | 'brightness';
export type SceneLamps = SceneState['lamps'];
export type NumericField = Exclude<ParameterField, 'effect'>;
export type SceneState = Schemas['SceneState'];
export type Effect = SceneState['effect'];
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
export const EMPTY_LIBRARY: Library = {
  slots: 8,
  max_schedule: 6,
  name_length: 12,
  presets: {},
  schedule: {},
};

// GET /api/state and WebSocket frames share a snapshot.
export type StateMessage = Schemas['StateResponse'];
