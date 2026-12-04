// Sends the scene changes made here (the `patch` event): the first change of a scene at once, then
// merged and sent at most every 40 ms, one request in flight per scene (`throttle.ts`); the server
// paces the devices. A failed command is logged, shown and undone by reloading the state.
import { toPatch } from '../core/parts.ts';
import type { SceneChange, SceneEdits, SceneId } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit, on, type MutationTarget } from '../state/events.ts';
import { store } from '../state/store.ts';
import { errorMessage, isInstanceConflict, patchScene } from './http.ts';
import { finishEdits, load, rejectMutationTarget } from './sync.ts';
import { createThrottle } from './throttle.ts';

const PATCH_INTERVAL_MS = 40;

type Batch = { target: MutationTarget; edits: SceneEdits };

async function send(id: SceneId, { target, edits }: Batch): Promise<void> {
  if (store.mutationTarget !== target) return;
  // A later edit may already be visible locally. Send each batch in its original queue order.
  const patch = Object.fromEntries(
    Object.entries(edits).flatMap(([field, edit]) => (edit ? [[field, edit.value]] : [])),
  ) as SceneChange;
  if (!Object.keys(patch).length) return;
  const started = performance.now();
  try {
    const reply = await patchScene(id, toPatch(patch), target.instance);
    if (store.mutationTarget !== target) return;
    finishEdits(id, edits, { ...reply, instance: reply.instance ?? target.instance });
    emit('sent', {
      id,
      verb: 'PATCH',
      body: null,
      patch,
      elapsed: performance.now() - started,
      error: null,
    });
  } catch (error) {
    if (store.mutationTarget !== target) return;
    if (isInstanceConflict(error)) rejectMutationTarget(target);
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
    previous.target === next.target
      ? { ...next, edits: { ...previous.edits, ...next.edits } }
      : next,
);

export const runSceneCommand = <T>(id: SceneId, send: () => Promise<T>, canceled: T): Promise<T> =>
  queue.run(id, send, canceled);

export function startPatchQueue(): void {
  on('patch', ({ id, edits, target }) => {
    if (store.mutationTarget !== target) return;
    const { disabled, ...ordinary } = edits;
    // A Zigbee scene with an incomplete group accepts disabled-only PATCH requests.
    if (disabled) queue.enqueue(id, { target, edits: { disabled } }, { isolated: true });
    if (Object.keys(ordinary).length) queue.enqueue(id, { target, edits: ordinary });
  });
  on('mutationTargetLost', queue.clear);
}
