// Setup edits from CONF (PATCH /api/setup/scenes/{id}) and the free Zigbee lights for its picker. An edit
// goes through the scene's queue like SAVE and LOAD, with the instance it was made against, and is never
// replayed after a conflict. Nothing is shown locally: the server rebuilds with a new instance and the
// panel redraws from the new config and snapshot (net/sync.ts).
import type { DeviceInfo, SceneEdit, SceneId } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit } from '../state/events.ts';
import { scenes, store } from '../state/store.ts';
import {
  command,
  errorMessage,
  INSTANCE_HEADER,
  isInstanceConflict,
  isUnavailable,
  readDevices,
} from './http.ts';
import { runSceneCommand } from './patch-queue.ts';
import { load, rejectMutationTarget } from './sync.ts';

const DEVICES_RETRY_MS = 1000;
const DEVICES_ATTEMPTS = 12;

export async function editScene(id: SceneId, edit: SceneEdit, text: string): Promise<boolean> {
  const target = store.mutationTarget;
  if (!target || !scenes.has(id)) return false;
  let reload: Promise<void> | undefined;
  const send = async (): Promise<boolean> => {
    if (store.mutationTarget !== target) return false;
    const started = performance.now();
    let message: string | null = null;
    let rebuilt: boolean;
    try {
      const { headers } = await command(`/api/setup/scenes/${id}`, 'PATCH', edit, target.instance);
      const next = headers.get(INSTANCE_HEADER);
      // A new instance is coming: nothing may be written against the old one meanwhile.
      rebuilt = next !== null && next !== target.instance;
    } catch (error) {
      message = errorMessage(error);
      rebuilt = isInstanceConflict(error);
    }
    if (store.mutationTarget !== target) return false;
    if (rebuilt) rejectMutationTarget(target);
    emit('sent', {
      id,
      verb: 'PATCH',
      body: text,
      patch: null,
      elapsed: performance.now() - started,
      error: message,
    });
    if (message !== null) notify(message);
    reload = load();
    return message === null;
  };
  const ok = await runSceneCommand(id, send, false);
  await reload;
  return ok;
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
