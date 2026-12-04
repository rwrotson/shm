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
// The values of one subscene (part); Zigbee parts have no effect or Velocity.
export type PartState = Schemas['PartState'];
export type ParameterField = 'hue' | 'saturation' | 'brightness' | 'effect' | 'velocity';
// The fields a lamp of a Zigbee scene may set for itself.
export type LampField = 'hue' | 'saturation' | 'brightness';
export type NumericField = Exclude<ParameterField, 'effect'>;
export type SceneState = Schemas['SceneState'];
export type SceneLamps = SceneState['lamps'];
export type Effect = Schemas['Effect'];
// A part field as a local edit and PATCH-queue key: `parts.<n>.<field>`, n from 1 (the server's
// part number), so the columns of a scene merge and reconcile independently.
export type PartKey = `parts.${number}.${ParameterField}`;
type SceneField = 'power' | 'active' | 'disabled' | 'lamps';
export type Field = SceneField | PartKey;
// A local change by edit key; the queue turns it into the server's ZonePatch (`toPatch`).
export type SceneChange = Partial<Pick<SceneState, SceneField> & Record<PartKey, number | Effect>>;
export type ScenePatch = Schemas['ZonePatch'];
type EditAck = { instance: string | null; revision: number; checked: boolean };
type LocalEdit = {
  version: number;
  value: SceneChange[Field];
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
