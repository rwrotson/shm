// Panel data shapes. Scene IDs, names, kinds and devices come from the setup config (GET /api/config);
// the code knows only kinds.
export type Effect = 'solid' | 'rainbow' | 'pulse' | 'chase' | null;
export type SceneId = string;
export type SceneKind = 'strip' | 'zigbee';
export type SceneConfig = {
  id: SceneId;
  name: string;
  kind: SceneKind;
  devices: string[];
  leds?: number;
  current_limit_ma?: number | null;
  strips?: { id: string; leds: number }[];
};
export type PsuConfig = { rating_ma: number; meter_max_ma: number; scenes: SceneId[] };
export type SetupConfig = { scenes: SceneConfig[]; psu: PsuConfig | null };
export type Field =
  'power' | 'hue' | 'saturation' | 'brightness' | 'effect' | 'velocity' | 'active' | 'disabled';
export type ParameterField = Exclude<Field, 'power' | 'active' | 'disabled'>;
export type NumericField = Exclude<ParameterField, 'effect'>;
export type SceneState = {
  id: SceneId;
  name: string;
  kind: SceneKind;
  devices: string[];
  // Lit devices while the scene is on (MASK); Zigbee scenes only.
  active: string[];
  // Devices switched off in CONF (Zigbee scenes): no commands, never lit by MASK.
  disabled: string[];
  // The preset slot last loaded, until the next change.
  preset: number | null;
  power: boolean;
  hue: number;
  saturation: number;
  brightness: number;
  effect: Effect;
  velocity: number;
  online: boolean;
  pending: boolean;
  error: string | null;
  revision: number;
};
export type ScenePatch = Partial<Pick<SceneState, Field>>;

// Presets and schedule (the server's library), sent with every state message.
export type PresetState = {
  power: boolean;
  hue: number;
  saturation: number;
  brightness: number;
  effect?: string | null;
  velocity?: number;
  active?: string[];
};
export type Preset = { name: string | null; state: PresetState };
// A schedule entry loads a preset slot or switches the scene off.
export type Action = { preset: number } | { power: false };
type Entry = { id: string; time: string; days: number[]; action: Action; enabled: boolean };
export type Library = {
  slots: number;
  presets: Record<string, Record<string, Preset>>;
  schedule: Record<string, Entry[]>;
};
export const EMPTY_LIBRARY: Library = { slots: 8, presets: {}, schedule: {} };

// GET /api/state and every WebSocket message (the API calls scenes "zones").
export type StateMessage = {
  zones: Record<SceneId, SceneState>;
  library?: Library;
  mqtt_connected: boolean;
};
