// HTTP and WebSocket share one stream of accepted snapshots. The panel projects its local edits
// over the latest snapshot until the server revision and the fader's protection allow reconciliation.
import type { SceneEdits, SceneId, SetupConfig, StateMessage } from '../core/types.ts';
import { EMPTY_LIBRARY } from '../core/types.ts';
import { emit, on } from '../state/events.ts';
import {
  applySetupConfig,
  fields,
  heldFields,
  LOCAL_EDIT_MS,
  localEdits,
  releasedFields,
  store,
  visibleScene,
} from '../state/store.ts';
import { notify } from '../ui/toast.ts';
import { errorMessage, readConfig, readState } from './http.ts';

let latest: StateMessage | undefined;
const retired = new Set<string>();
let generation = 0;
let httpRequests = 0;
let lastAcceptedRead = 0;
let socketFrames = 0;
let socketHasSnapshot = false;
let configRequest: Promise<SetupConfig> | undefined;
let timer: ReturnType<typeof setTimeout> | undefined;

export const instance = (): string | null => latest?.sync?.instance_id ?? null;

export function socketClosed(): void {
  socketHasSnapshot = false;
}

type ReadOrder = { request: number; frames: number; generation: number };

export function applyState(message: StateMessage, read?: ReadOrder): void {
  const incoming = message.sync?.instance_id ?? null;
  const previous = instance();
  if (incoming && retired.has(incoming)) return;
  if (read) {
    if (
      incoming !== previous &&
      (socketHasSnapshot || read.request < lastAcceptedRead || read.generation !== generation)
    )
      return;
    if (
      !message.sync &&
      (read.request !== httpRequests ||
        read.frames !== socketFrames ||
        read.generation !== generation)
    )
      return;
  } else {
    socketHasSnapshot = true;
    socketFrames += 1;
  }
  if (
    latest?.sync &&
    message.sync &&
    incoming === previous &&
    message.sync.sequence < latest.sync.sequence
  )
    return;
  if (latest && incoming !== previous) {
    if (previous) retired.add(previous);
    generation += 1;
    for (const edits of localEdits.values()) {
      for (const field of fields) {
        const ack = edits[field]?.ack;
        if (ack && ack.instance !== incoming) delete edits[field];
      }
    }
  }
  if (read) lastAcceptedRead = Math.max(lastAcceptedRead, read.request);
  latest = message;
  if (store.setup) renderSnapshot(message);
}

function renderSnapshot(message: StateMessage): void {
  const { zones } = message;
  // Older servers omit per-lamp fields and the library.
  store.serverStates = Object.fromEntries(
    store.ids.map((id) => {
      const remote = zones[id];
      return [
        id,
        {
          ...remote,
          active: remote.active ?? [...remote.devices],
          disabled: remote.disabled ?? [],
          preset: remote.preset ?? null,
        },
      ];
    }),
  );
  store.library = message.library ?? EMPTY_LIBRARY;
  store.brokerOnline = message.mqtt_connected;
  emit('connection', {
    text: store.brokerOnline ? 'CONNECTED' : 'DISCONNECTED',
    connected: store.brokerOnline,
  });
  reconcile();
}

function reconcile(): void {
  if (!store.serverStates) return;
  const now = Date.now();
  clearTimeout(timer);
  let next = Infinity;
  for (const [key, until] of releasedFields) {
    if (until <= now) releasedFields.delete(key);
    else next = Math.min(next, until);
  }

  let reload = false;
  for (const [id, edits] of localEdits) {
    const revision = store.serverStates[id].revision;
    const seriesFinished = Object.values(edits).every((edit) => edit.ack);
    let checkScene = false;
    for (const field of fields) {
      const edit = edits[field];
      if (!edit?.ack) continue;
      const key = `${id}:${field}`;
      if (heldFields.has(key)) continue;
      const until = Math.max(edit.changedAt + LOCAL_EDIT_MS, releasedFields.get(key) ?? 0);
      if (until > now) {
        next = Math.min(next, until);
      } else if (edit.ack.instance === instance() && revision >= edit.ack.revision) {
        delete edits[field];
      } else if (seriesFinished && !edit.ack.checked) {
        checkScene = true;
      }
    }
    if (checkScene) {
      for (const edit of Object.values(edits)) {
        if (edit.ack) edit.ack.checked = true;
      }
      reload = true;
    }
    if (Object.keys(edits).length === 0) localEdits.delete(id);
  }
  if (Number.isFinite(next)) timer = setTimeout(reconcile, next - now);

  const first = !store.states;
  store.states = Object.fromEntries(store.ids.map((id) => [id, visibleScene(id)]));
  emit('state', { first });
  if (reload) void load();
}

on('release', reconcile);

export function finishEdits(
  id: SceneId,
  sent: SceneEdits,
  reply?: { instance: string | null; revision: number },
): void {
  const edits = localEdits.get(id);
  if (!edits) return;
  for (const field of fields) {
    const edit = edits[field];
    if (!edit || edit.version !== sent[field]?.version) continue;
    if (reply && !(reply.instance && retired.has(reply.instance))) {
      edit.ack = { ...reply, checked: false };
    } else {
      delete edits[field];
    }
  }
  reconcile();
}

export async function load(): Promise<void> {
  try {
    if (!store.setup) {
      configRequest ??= readConfig().finally(() => {
        configRequest = undefined;
      });
      const config = await configRequest;
      if (!store.setup) {
        applySetupConfig(config);
        emit('setup', config);
        if (latest) renderSnapshot(latest);
      }
    }
    const order = { request: ++httpRequests, frames: socketFrames, generation };
    applyState(await readState(), order);
  } catch (error) {
    notify(errorMessage(error));
  }
}
