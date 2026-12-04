// LOG: the last commands like a terminal, newest at the bottom, as many whole rows as fit, and the RTT stats.
import { effectName } from '../core/effects.ts';
import { toMidi } from '../core/midi.ts';
import { parsePartKey } from '../core/parts.ts';
import type { Effect, Field, SceneChange, SceneId, SceneLamps } from '../core/types.ts';
import { onResize } from '../ui/resize.ts';
import { on } from '../state/events.ts';
import { sceneNumbers, store } from '../state/store.ts';
import { lampList, litLamps } from '../core/lamps.ts';
import { logKeys } from './parameters.ts';

const LOG_BUFFER = 200;
const RTT_WINDOW = 20;

const roundTrips: number[] = [];
let logList: HTMLOListElement;
let logStats: HTMLElement;

export function createLog(list: HTMLOListElement, stats: HTMLElement): void {
  logList = list;
  logStats = stats;
  onResize(list, fitLog);
  on('sent', ({ id, verb, body, patch, elapsed, error }) =>
    logRow(id, verb, patch ? formatPatch(id!, patch) : body!, elapsed, error),
  );
  on('state', updateStats);
}

// Lamps with their own values: `3:hue=64,bri=80 5:sat=0`, or NONE.
function formatLamps(devices: string[], lamps: SceneLamps): string {
  const own = devices.flatMap((device, i) => {
    const values = (['hue', 'saturation', 'brightness'] as const).flatMap((field) => {
      const value = lamps[device]?.[field];
      return value === undefined ? [] : [`${logKeys[field]}=${Math.round(toMidi(field, value))}`];
    });
    return values.length ? [`${i + 1}:${values.join(',')}`] : [];
  });
  return own.length ? own.join(' ') : 'NONE';
}

// Fields in MIDI positions, lamps by number; values of parts after the first carry `p<n>.`.
function formatPatch(id: SceneId, patch: SceneChange): string {
  const state = store.states![id];
  return (Object.keys(patch) as Field[])
    .map((key) => {
      if (key === 'power') return `pwr=${patch.power ? 1 : 0}`;
      if (key === 'active')
        return `mask=${lampList(litLamps({ ...state, active: patch.active! }))}`;
      if (key === 'disabled')
        return `dis=${lampList(state.devices.flatMap((device, i) => (patch.disabled!.includes(device) ? [i + 1] : [])))}`;
      if (key === 'lamps') return `lamps=${formatLamps(state.devices, patch.lamps!)}`;
      const { part, field } = parsePartKey(key)!;
      const prefix = part > 1 ? `p${part}.` : '';
      const value = patch[key];
      if (field === 'effect') return `${prefix}eff=${effectName((value ?? null) as Effect)}`;
      return `${prefix}${logKeys[field]}=${Math.round(toMidi(field, value as number))}`;
    })
    .join(' ');
}

function logRow(
  id: SceneId | null,
  verb: string,
  body: string,
  elapsed: number,
  error: string | null,
): void {
  if (!error) {
    roundTrips.push(elapsed);
    if (roundTrips.length > RTT_WINDOW) roundTrips.shift();
  }
  const row = document.createElement('li');
  row.classList.toggle('is-error', error !== null);
  const cells = [
    new Date().toTimeString().slice(0, 8),
    error ? 'ERR' : verb,
    id === null ? '--' : sceneNumbers.get(id)!.label,
    error ? `${body} · ${error}` : body,
    `${Math.round(elapsed)} MS`,
  ];
  for (const [index, text] of cells.entries()) {
    const cell = document.createElement('span');
    cell.className = ['log-time', 'log-verb', 'log-scene', 'log-body', 'log-ms'][index];
    cell.textContent = text;
    row.append(cell);
  }
  logList.append(row);
  while (logList.children.length > LOG_BUFFER) logList.firstElementChild!.remove();
  fitLog();
  updateStats();
}

// The log never scrolls: it shows the newest rows that fit and hides the rest.
function fitLog(): void {
  const style = getComputedStyle(logList);
  // A row may extend into the bottom padding as long as it stays inside the frame.
  const height = logList.clientHeight - parseFloat(style.paddingTop);
  const rowHeight = parseFloat(style.getPropertyValue('--log-row'));
  const capacity = Math.max(1, Math.floor(height / rowHeight));
  const rows = [...logList.children] as HTMLElement[];
  rows.forEach((row, index) => {
    row.hidden = index < rows.length - capacity;
  });
}

function updateStats(): void {
  const { states, ids } = store;
  const revision = states ? Math.max(...ids.map((id) => states[id].revision)) : 0;
  const rtt = roundTrips.length
    ? `RTT ${Math.round(roundTrips.reduce((sum, value) => sum + value, 0) / roundTrips.length)} MS · MAX ${Math.round(Math.max(...roundTrips))}`
    : 'RTT —';
  logStats.textContent = `${rtt} · REV ${String(revision).padStart(4, '0')}`;
}
