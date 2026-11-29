// Sends the scene changes made here (the `patch` event): the first change of a scene at once, then
// merged and sent at most every 40 ms, one request in flight per scene (`throttle.ts`); the server
// paces the devices. A failed command is logged, shown and undone by reloading the state.
import type { SceneId, ScenePatch } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit, on } from '../state/events.ts';
import { localEdit } from '../state/store.ts';
import { command, errorMessage } from './http.ts';
import { load } from './sync.ts';
import { createThrottle } from './throttle.ts';

const PATCH_INTERVAL_MS = 40;

async function send(id: SceneId, patch: ScenePatch): Promise<void> {
  const started = performance.now();
  try {
    await command(`/api/zones/${id}`, 'PATCH', patch, 'any');
    emit('sent', {
      id,
      verb: 'PATCH',
      body: null,
      patch,
      elapsed: performance.now() - started,
      error: null,
    });
  } catch (error) {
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
    for (const key of Object.keys(patch)) localEdit.delete(`${id}:${key}`);
    await load();
  }
}

const enqueue = createThrottle<SceneId, ScenePatch>(send, PATCH_INTERVAL_MS);

export const startPatchQueue = (): void => on('patch', ({ id, patch }) => enqueue(id, patch));
