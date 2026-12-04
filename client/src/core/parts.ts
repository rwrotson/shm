// Scene parts (subscenes): edit keys `parts.<n>.<field>` and their values in a scene state.
import type {
  Field,
  ParameterField,
  PartKey,
  PartState,
  SceneChange,
  ScenePatch,
  SceneState,
} from './types.ts';

// Defaults of the fields a Zigbee part does not carry.
const VELOCITY = 50;

export const partKey = (part: number, field: ParameterField): PartKey => `parts.${part}.${field}`;

// The part number (from 1) and field of a part key, or null for a scene field.
export function parsePartKey(key: string): { part: number; field: ParameterField } | null {
  const match = /^parts\.(\d+)\.(hue|saturation|brightness|effect|velocity)$/.exec(key);
  return match ? { part: Number(match[1]), field: match[2] as ParameterField } : null;
}

// A part's values with the strip-only fields filled in.
export const partValues = (state: Pick<SceneState, 'parts'>, part = 1): Required<PartState> => {
  const values = state.parts[part - 1] ?? state.parts[0];
  return { ...values, effect: values.effect ?? null, velocity: values.velocity ?? VELOCITY };
};

// The value of an edit key in a state (undefined for a missing part).
export function fieldValue(state: SceneState, key: Field): SceneChange[Field] {
  const parsed = parsePartKey(key);
  if (!parsed) return state[key as 'power' | 'active' | 'disabled' | 'lamps'];
  return state.parts[parsed.part - 1]?.[parsed.field];
}

// A copy of the state with one edit key set; a key for a missing part changes nothing.
export function withField(state: SceneState, key: Field, value: SceneChange[Field]): SceneState {
  const parsed = parsePartKey(key);
  if (!parsed) return { ...state, [key]: value };
  const part = state.parts[parsed.part - 1];
  if (!part) return state;
  const parts = state.parts.slice();
  parts[parsed.part - 1] = { ...part, [parsed.field]: value };
  return { ...state, parts };
}

// The server PATCH body of a local change: part keys become the sparse `parts` map.
export function toPatch(change: SceneChange): ScenePatch {
  const patch: ScenePatch = {};
  for (const [key, value] of Object.entries(change) as [Field, SceneChange[Field]][]) {
    const parsed = parsePartKey(key);
    if (!parsed) {
      Object.assign(patch, { [key]: value });
      continue;
    }
    const parts = (patch.parts ??= {});
    Object.assign((parts[String(parsed.part)] ??= {}), { [parsed.field]: value });
  }
  return patch;
}
