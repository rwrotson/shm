// Sends the scene changes made here (the `patch` event): merged per scene for 55 ms, one request in
// flight per scene. A failed command is logged, shown and undone by reloading the state.
import type { SceneId, ScenePatch } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit, on } from '../state/events.ts';
import { localEdit } from '../state/store.ts';
import { command, errorMessage } from './http.ts';
import { load } from './sync.ts';

const PATCH_DELAY_MS = 55;

type Queue = { pending: ScenePatch | null; timer: number; inFlight: boolean };
const queues = new Map<SceneId, Queue>();
const queueOf = (id: SceneId): Queue => {
  let queue = queues.get(id);
  if (!queue) queues.set(id, (queue = { pending: null, timer: 0, inFlight: false }));
  return queue;
};

function enqueue(id: SceneId, patch: ScenePatch): void {
  const queue = queueOf(id);
  queue.pending = { ...queue.pending, ...patch };
  clearTimeout(queue.timer);
  queue.timer = setTimeout(() => void send(id), PATCH_DELAY_MS);
}

async function send(id: SceneId): Promise<void> {
  const queue = queueOf(id);
  if (queue.inFlight) return;
  const patch = queue.pending;
  if (!patch) return;
  queue.pending = null;
  queue.inFlight = true;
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
  } finally {
    queue.inFlight = false;
    if (queue.pending) void send(id);
  }
}

export const startPatchQueue = (): void => on('patch', ({ id, patch }) => enqueue(id, patch));
