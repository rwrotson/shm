// Sends the scene changes made here (the `patch` event): the first change of a scene at once, then
// merged and sent at most every 40 ms, one request in flight per scene (`throttle.ts`); the server
// paces the devices. A failed command is logged, shown and undone by reloading the state.
import type { Field, SceneEdits, SceneId, ScenePatch } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit, on } from '../state/events.ts';
import { localEdits, store } from '../state/store.ts';
import { errorMessage, patchScene } from './http.ts';
import { finishEdits, instance, load } from './sync.ts';
import { createThrottle } from './throttle.ts';

const PATCH_INTERVAL_MS = 40;

async function send(id: SceneId, edits: SceneEdits): Promise<void> {
  const setup = store.setup;
  const current = localEdits.get(id);
  const pending = Object.entries(edits).filter(
    ([field, edit]) => edit.version === current?.[field as Field]?.version,
  );
  if (!pending.length) return;
  const queued: SceneEdits = Object.fromEntries(pending);
  const patch: ScenePatch = Object.fromEntries(pending.map(([field, edit]) => [field, edit.value]));
  if (patch.active && patch.disabled) {
    patch.active = patch.active.filter((device) => !patch.disabled!.includes(device));
  }
  const sentTo = instance();
  const started = performance.now();
  try {
    const reply = await patchScene(id, patch);
    if (store.setup !== setup) return;
    finishEdits(id, queued, { ...reply, instance: reply.instance ?? sentTo });
    emit('sent', {
      id,
      verb: 'PATCH',
      body: null,
      patch,
      elapsed: performance.now() - started,
      error: null,
    });
  } catch (error) {
    if (store.setup !== setup) return;
    const message = errorMessage(error);
    emit('sent', {
      id,
      verb: 'PATCH',
      body: null,
      patch,
      elapsed: performance.now() - started,
      error: message,
    });
    notify(message);
    finishEdits(id, queued);
    void load();
  }
}

const enqueue = createThrottle<SceneId, SceneEdits>(send, PATCH_INTERVAL_MS);

export const startPatchQueue = (): void => on('patch', ({ id, edits }) => enqueue(id, edits));
