// Setup edits from CONF (PATCH, DELETE /api/setup/scenes/{id}), NEW (POST /api/setup/scenes), the column order (PUT /api/setup/order) and the free Zigbee lights for its picker. An edit
// goes through the scene's queue like SAVE and LOAD, with the instance it was made against, and is never
// replayed after a conflict. Nothing is shown locally: the server rebuilds with a new instance and the
// panel redraws from the new config and snapshot (net/sync.ts).
import type { DeviceInfo, SceneEdit, SceneId, SceneKind, SetupConfig } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit } from '../state/events.ts';
import { scenes, store } from '../state/store.ts';
import {
  command,
  errorMessage,
  INSTANCE_HEADER,
  isInstanceConflict,
  isUnavailable,
  parseJson,
  readDevices,
} from './http.ts';
import { runSceneCommand } from './patch-queue.ts';
import { load, rejectMutationTarget } from './sync.ts';

const DEVICES_RETRY_MS = 1000;
const DEVICES_ATTEMPTS = 12;

// Scene-less requests (NEW, order) share one queue, away from any scene's.
const SETUP_QUEUE = '#setup';

type SetupRequest = {
  // The queue and the LOG scene; null logs `--`.
  queue: SceneId;
  log: SceneId | null;
  method: 'POST' | 'PATCH' | 'DELETE' | 'PUT';
  url: string;
  body?: unknown;
  text: string;
};

// Sends one setup request through the queue: the response text, or null when it failed or was dropped.
async function setupRequest(request: SetupRequest): Promise<string | null> {
  const target = store.mutationTarget;
  if (!target) return null;
  let reload: Promise<void> | undefined;
  const send = async (): Promise<string | null> => {
    if (store.mutationTarget !== target) return null;
    const started = performance.now();
    let message: string | null = null;
    let reply: string | null = null;
    let rebuilt: boolean;
    try {
      const { headers, text } = await command(
        request.url,
        request.method,
        request.body,
        target.instance,
      );
      reply = text;
      const next = headers.get(INSTANCE_HEADER);
      // A new instance is coming: nothing may be written against the old one meanwhile.
      rebuilt = next !== null && next !== target.instance;
    } catch (error) {
      message = errorMessage(error);
      rebuilt = isInstanceConflict(error);
    }
    if (store.mutationTarget !== target) return null;
    if (rebuilt) rejectMutationTarget(target);
    emit('sent', {
      id: request.log,
      verb: request.method,
      body: request.text,
      patch: null,
      elapsed: performance.now() - started,
      error: message,
    });
    if (message !== null) notify(message);
    reload = load();
    return message === null ? reply : null;
  };
  const reply = await runSceneCommand(request.queue, send, null);
  await reload;
  return reply;
}

export async function editScene(id: SceneId, edit: SceneEdit, text: string): Promise<boolean> {
  if (!scenes.has(id)) return false;
  const reply = await setupRequest({
    queue: id,
    log: id,
    method: 'PATCH',
    url: `/api/setup/scenes/${id}`,
    body: edit,
    text,
  });
  return reply !== null;
}

// Adds an empty scene at the end; the id of the new scene, or null when the server refused. Once the
// panel has been rebuilt, `created` announces the scene, so the screen can open its CONF.
export async function createScene(name: string, kind: SceneKind): Promise<SceneId | null> {
  const reply = await setupRequest({
    queue: SETUP_QUEUE,
    log: null,
    method: 'POST',
    url: '/api/setup/scenes',
    body: { name, kind },
    text: `new ${kind} ${name.toUpperCase()}`,
  });
  if (reply === null) return null;
  const id = parseJson<SetupConfig>(reply).scenes.at(-1)?.id;
  if (!id) return null;
  store.openScene = id;
  emit('created', id);
  return id;
}

export async function deleteScene(id: SceneId): Promise<boolean> {
  if (!scenes.has(id)) return false;
  const reply = await setupRequest({
    queue: id,
    log: id,
    method: 'DELETE',
    url: `/api/setup/scenes/${id}`,
    text: 'delete scene',
  });
  return reply !== null;
}

// Puts the scenes in a new column order; `moved` is the scene the user moved (for the LOG).
export async function orderScenes(ids: SceneId[], moved: SceneId): Promise<boolean> {
  const reply = await setupRequest({
    queue: SETUP_QUEUE,
    log: moved,
    method: 'PUT',
    url: '/api/setup/order',
    body: { ids },
    text: `order ${String(ids.indexOf(moved) + 1)}`,
  });
  return reply !== null;
}

export type DeviceList = { ok: true; devices: DeviceInfo[] } | { ok: false; message: string };

// The lights of the bridge; it answers 503 for a few seconds after every rebuild, so retry those.
export async function loadDevices(isCurrent: () => boolean): Promise<DeviceList> {
  let message = 'Zigbee bridge is unavailable';
  for (let attempt = 0; attempt < DEVICES_ATTEMPTS && isCurrent(); attempt++) {
    try {
      return { ok: true, devices: await readDevices() };
    } catch (error) {
      if (!isUnavailable(error)) return { ok: false, message: errorMessage(error) };
      message = errorMessage(error);
    }
    await new Promise((resolve) => setTimeout(resolve, DEVICES_RETRY_MS));
  }
  return { ok: false, message };
}
