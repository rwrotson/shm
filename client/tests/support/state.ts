import type { Library, SceneState, SetupConfig, StateMessage } from '../../src/core/types.ts';

export const setupConfig: SetupConfig = {
  scenes: [{ id: 'a', name: 'A', kind: 'zigbee', devices: ['a_1'], subscenes: [['a_1']] }],
  psu: null,
};

export const sceneState = (overrides: Partial<SceneState> = {}): SceneState => ({
  id: 'a',
  name: 'A',
  kind: 'zigbee',
  devices: ['a_1'],
  active: ['a_1'],
  disabled: [],
  lamps: {},
  preset: null,
  power: true,
  hue: 0,
  saturation: 100,
  brightness: 50,
  effect: null,
  velocity: 50,
  online: true,
  pending: false,
  error: null,
  revision: 0,
  ...overrides,
});

export type StateMessageOptions = {
  zones?: Record<string, SceneState>;
  sequence?: number;
  instance_id?: string;
  library?: Library;
  mqtt_connected?: boolean;
};

export const stateMessage = ({
  zones = { a: sceneState() },
  sequence = 0,
  instance_id = 'first',
  library = { slots: 8, max_schedule: 6, name_length: 12, presets: {}, schedule: {} },
  mqtt_connected = true,
}: StateMessageOptions = {}): StateMessage => ({
  zones,
  library,
  mqtt_connected,
  sync: { instance_id, sequence },
});
