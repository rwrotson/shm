// Sends the scene changes made here (the `patch` event): the first change of a scene at once, then
// merged and sent at most every 40 ms, one request in flight per scene (`throttle.ts`); the server
// paces the devices. A failed command is logged, shown and undone by reloading the state.
import type { SceneEdits, SceneId, ScenePatch, SetupConfig } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit, on } from '../state/events.ts';
import { store } from '../state/store.ts';
import { errorMessage, patchScene } from './http.ts';
import { finishEdits, instance, load } from './sync.ts';
import { createThrottle } from './throttle.ts';

const PATCH_INTERVAL_MS = 40;

type Batch = { setup: SetupConfig | null; edits: SceneEdits };

async function send(id: SceneId, { setup, edits }: Batch): Promise<void> {
  if (store.setup !== setup) return;
  // A later edit may already be visible locally. The server still needs this batch before SAVE or LOAD.
  const patch: ScenePatch = Object.fromEntries(
    Object.entries(edits).map(([field, edit]) => [field, edit.value]),
  );
  if (!Object.keys(patch).length) return;
  if (patch.active && patch.disabled) {
    patch.active = patch.active.filter((device) => !patch.disabled!.includes(device));
  }
  const sentTo = instance();
  const started = performance.now();
  try {
    const reply = await patchScene(id, patch);
    if (store.setup !== setup) return;
    finishEdits(id, edits, { ...reply, instance: reply.instance ?? sentTo });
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
    finishEdits(id, edits);
    void load();
  }
}

const queue = createThrottle<SceneId, Batch>(
  send,
  PATCH_INTERVAL_MS,
  undefined,
  (previous, next) =>
    previous.setup === next.setup ? { ...next, edits: { ...previous.edits, ...next.edits } } : next,
);

export const runSceneCommand = queue.run;

export const startPatchQueue = (): void =>
  on('patch', ({ id, edits }) => queue.enqueue(id, { setup: store.setup, edits }));
