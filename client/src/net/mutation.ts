// The flow shared by setup edits (net/setup.ts) and library requests (net/library.ts): one mutation against
// the rendered instance, logged as `sent`, followed by a reload of the state.
import type { SceneId } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit } from '../state/events.ts';
import { store } from '../state/store.ts';
import { command, errorMessage, INSTANCE_HEADER, isInstanceConflict } from './http.ts';
import { runSceneCommand } from './patch-queue.ts';
import { load, rejectMutationTarget } from './sync.ts';

export type Mutation<T> = {
  // The scene's queue (or a shared one); null sends at once, outside any queue.
  queue: SceneId | null;
  // The LOG scene; null logs `--`.
  log: SceneId | null;
  method: string;
  url: string;
  body?: unknown;
  text: string;
  idempotencyKey?: string | null;
  // Whether a success carrying another instance than the target's means the server rebuilt.
  newInstanceRebuilds: boolean;
  // Whether the result is dropped (`skipped`) when the target changed while the state reloaded.
  dropWhenRetargeted: boolean;
  // The result of a success; throwing makes it a failure.
  onReply: (response: string) => T;
  // The result of a failure.
  onError: (error: unknown) => T;
  // The result when there is no target, the target changed or the queue cancelled the request.
  skipped: T;
};

export async function mutate<T>(mutation: Mutation<T>): Promise<T> {
  const target = store.mutationTarget;
  if (!target) return mutation.skipped;
  let reload: Promise<void> | undefined;
  const send = async (): Promise<T> => {
    if (store.mutationTarget !== target) return mutation.skipped;
    const started = performance.now();
    let message: string | null = null;
    let rebuilt: boolean;
    let result: T;
    try {
      const { headers, text } = await command(
        mutation.url,
        mutation.method,
        mutation.body,
        target.instance,
        mutation.idempotencyKey,
      );
      const next = headers.get(INSTANCE_HEADER);
      // A new instance is coming: nothing may be written against the old one meanwhile.
      rebuilt = mutation.newInstanceRebuilds && next !== null && next !== target.instance;
      result = mutation.onReply(text);
    } catch (error) {
      message = errorMessage(error);
      rebuilt = isInstanceConflict(error);
      result = mutation.onError(error);
    }
    if (store.mutationTarget !== target) return mutation.skipped;
    if (rebuilt) rejectMutationTarget(target);
    emit('sent', {
      id: mutation.log,
      verb: mutation.method,
      body: mutation.text,
      patch: null,
      elapsed: performance.now() - started,
      error: message,
    });
    if (message !== null) notify(message);
    reload = load();
    return result;
  };
  const result = await (mutation.queue === null
    ? send()
    : runSceneCommand(mutation.queue, send, mutation.skipped));
  await reload;
  return mutation.dropWhenRetargeted && store.mutationTarget !== target ? mutation.skipped : result;
}
