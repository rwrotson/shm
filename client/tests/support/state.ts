import type {
  Library,
  PartState,
  ScenePatch,
  SceneState,
  SetupConfig,
  StateMessage,
} from '../../src/core/types.ts';

export const setupConfig: SetupConfig = {
  scenes: [{ id: 'a', name: 'A', kind: 'zigbee', devices: ['a_1'], subscenes: [['a_1']] }],
  psu: null,
};

const PART_FIELDS = ['hue', 'saturation', 'brightness', 'effect', 'velocity'] as const;

// A scene state; flat part values (`hue`, `brightness`, ...) go to part 1.
export const sceneState = (
  overrides: Partial<SceneState> & Partial<PartState> = {},
): SceneState => {
  const part: PartState = { hue: 0, saturation: 100, brightness: 50, effect: null, velocity: 50 };
  const scene: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(overrides)) {
    if ((PART_FIELDS as readonly string[]).includes(key)) Object.assign(part, { [key]: value });
    else scene[key] = value;
  }
  return {
    id: 'a',
    name: 'A',
    kind: 'zigbee',
    devices: ['a_1'],
    active: ['a_1'],
    disabled: [],
    lamps: {},
    preset: null,
    power: true,
    parts: [part],
    online: true,
    pending: false,
    error: null,
    revision: 0,
    ...scene,
  };
};

// Part 1 of a scene state.
export const part1 = (state: SceneState | undefined): PartState => state!.parts[0];

// Apply a PATCH body as the server does: parts merge field by field.
export function applyPatch(scene: SceneState, patch: ScenePatch): void {
  const { parts, ...rest } = patch;
  Object.assign(scene, rest);
  for (const [number, values] of Object.entries(parts ?? {})) {
    const index = Number(number) - 1;
    scene.parts[index] = { ...scene.parts[index], ...values };
  }
}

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
