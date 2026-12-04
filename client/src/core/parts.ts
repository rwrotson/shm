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

// The part (from 1) that holds a device, 1 when no part lists it.
export const partOfDevice = (subscenes: readonly (readonly string[])[], device: string): number =>
  subscenes.findIndex((devices) => devices.includes(device)) + 1 || 1;

// The scene numbers (from 1, the MASK numbering) of a part's devices.
export const partNumbers = (devices: readonly string[], part: readonly string[]): number[] =>
  devices.flatMap((device, i) => (part.includes(device) ? [i + 1] : []));

// The column left (-1) or right (+1) of a part in a row of `count` columns, or null at the edge.
export function stepPart(part: number, count: number, step: number): number | null {
  const next = part + step;
  return next >= 1 && next <= count ? next : null;
}

// The column a move lands on when it enters a row from the left (step 1) or right (-1).
export const entryPart = (count: number, step: number): number => (step > 0 ? 1 : count);

// Vertical keyboard move through a card's controls in DOM order. `rows[i]` names the part row that
// holds control i (null: a control alone in its row). Controls of one row are its columns; the move
// goes to the previous or next row, same column (the last one when that row has fewer).
export function moveVertically(
  rows: readonly (string | null)[],
  index: number,
  step: number,
): number | undefined {
  const bounds = (at: number): [number, number] => {
    const key = rows[at];
    let start = at;
    let end = at;
    if (key !== null) {
      while (start > 0 && rows[start - 1] === key) start--;
      while (end < rows.length - 1 && rows[end + 1] === key) end++;
    }
    return [start, end];
  };
  const [start, end] = bounds(index);
  const edge = step > 0 ? end + 1 : start - 1;
  if (edge < 0 || edge >= rows.length) return undefined;
  const [nextStart, nextEnd] = bounds(edge);
  return Math.min(nextStart + (index - start), nextEnd);
}

const MAX_PARTS = 3;

// The partition after a device moves to the next part (1→2→3→1; never more than MAX_PARTS parts).
// A new part is only opened for a device that has company; the last device of its part goes back to
// part 1 instead. Parts are compacted and keep the scene's device order.
export function cycleDevicePart(
  parts: readonly (readonly string[])[],
  devices: readonly string[],
  device: string,
): string[][] {
  const from = partOfDevice(parts, device);
  const alone = (parts[from - 1]?.length ?? 0) <= 1;
  let to = from >= MAX_PARTS ? 1 : from + 1;
  if (to > parts.length && alone) to = 1;
  const next: string[][] = Array.from({ length: Math.max(parts.length, to) }, () => []);
  for (const item of devices) {
    const part = item === device ? to : partOfDevice(parts, item);
    next[part - 1].push(item);
  }
  return next.filter((part) => part.length);
}
