// HTTP and WebSocket share one stream of accepted snapshots. The panel projects its local edits
// over the latest snapshot until the server revision and the fader's protection allow reconciliation.
import type { SceneEdits, SceneId, SetupConfig, StateMessage } from '../core/types.ts';
import { EMPTY_LIBRARY } from '../core/types.ts';
import { emit, on, type MutationTarget } from '../state/events.ts';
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

const CONFIG_RETRY_MS = 1500;
let latest: StateMessage | undefined;
const retired = new Set<string>();
let generation = 0;
let httpRequests = 0;
let lastAcceptedRead = 0;
let socketFrames = 0;
let socketHasSnapshot = false;
let reconnecting = false;
let configGeneration = 0;
let configInstance: string | null = null;
let configRequest: { generation: number; done: Promise<void> } | undefined;
let configRetry: ReturnType<typeof setTimeout> | undefined;
let timer: ReturnType<typeof setTimeout> | undefined;

const instance = (): string | null => latest?.sync?.instance_id ?? null;

export function socketClosed(): void {
  socketHasSnapshot = false;
  reconnecting = true;
  emit('connection', { text: 'RECONNECTING', connected: false });
}

function invalidateMutationTarget(): void {
  store.mutationTarget = null;
  localEdits.clear();
  heldFields.clear();
  releasedFields.clear();
  clearTimeout(timer);
  emit('mutationTargetLost', undefined);
}

export function rejectMutationTarget(target: MutationTarget): void {
  if (store.mutationTarget !== target || !target.instance) return;
  // The write reached another instance, even if the old socket is still open.
  retired.add(target.instance);
  socketHasSnapshot = false;
  invalidateMutationTarget();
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
  const instanceChanged = latest !== undefined && incoming !== previous;
  if (instanceChanged) {
    if (previous) retired.add(previous);
    invalidateMutationTarget();
  }
  if (
    instanceChanged ||
    (!latest && store.setup && !matchesSnapshot(store.setup, configInstance, message))
  ) {
    generation += 1;
    clearTimeout(configRetry);
    configRetry = undefined;
  }
  if (read) lastAcceptedRead = Math.max(lastAcceptedRead, read.request);
  const recovered = reconnecting && !read;
  if (recovered) reconnecting = false;
  latest = message;
  if (store.setup && configGeneration === generation) renderSnapshot(message);
  else {
    if (recovered) reportBrokerConnection(message.mqtt_connected);
    void refreshConfig();
  }
}

function matchesSnapshot(
  config: SetupConfig,
  source: string | null,
  message: StateMessage,
): boolean {
  return (
    (!source || !message.sync || source === message.sync.instance_id) &&
    config.scenes.length === Object.keys(message.zones).length &&
    config.scenes.every(({ id }) => Object.hasOwn(message.zones, id))
  );
}

function configSignature(config: SetupConfig): string {
  return JSON.stringify(config, (_key, value: unknown) =>
    value && typeof value === 'object' && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b)))
      : value,
  );
}

function refreshConfig(): Promise<void> {
  if ((store.setup && configGeneration === generation) || configRetry) return Promise.resolve();
  if (configRequest?.generation === generation) return configRequest.done;
  const started = generation;
  const done = fetchConfig(started).finally(() => {
    if (configRequest?.generation === started) configRequest = undefined;
  });
  configRequest = { generation: started, done };
  return done;
}

async function fetchConfig(started: number): Promise<void> {
  let reply: Awaited<ReturnType<typeof readConfig>> | undefined;
  try {
    reply = await readConfig();
  } catch (error) {
    if (started === generation) notify(errorMessage(error));
  }
  if (started !== generation) return;
  if (!reply || (latest && !matchesSnapshot(reply.config, reply.instance, latest))) {
    configRetry = setTimeout(() => {
      configRetry = undefined;
      void load();
    }, CONFIG_RETRY_MS);
    return;
  }
  const { config } = reply;
  configGeneration = started;
  configInstance = reply.instance;
  if (!store.setup || configSignature(config) !== configSignature(store.setup)) {
    applySetupConfig(config);
    emit('setup', config);
  }
  if (latest) renderSnapshot(latest);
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
  if (!reconnecting) reportBrokerConnection(store.brokerOnline);
  store.mutationTarget ??= { instance: message.sync?.instance_id ?? null };
  reconcile();
}

function reportBrokerConnection(online: boolean): void {
  emit('connection', {
    text: online ? 'CONNECTED' : 'DISCONNECTED',
    connected: online,
  });
}

function reconcile(): void {
  if (!store.serverStates || !store.mutationTarget) return;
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
    const setup = refreshConfig();
    if (!store.setup) await setup;
    const order = { request: ++httpRequests, frames: socketFrames, generation };
    applyState(await readState(), order);
    await refreshConfig();
  } catch (error) {
    notify(errorMessage(error));
  }
}
