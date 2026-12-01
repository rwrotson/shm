// Library requests (presets, schedule): logged like patches; the state is reloaded afterwards.
import type { SceneId } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit } from '../state/events.ts';
import { scenes, store } from '../state/store.ts';
import { command, errorMessage, isInstanceConflict } from './http.ts';
import { runSceneCommand } from './patch-queue.ts';
import { load, rejectMutationTarget } from './sync.ts';

export async function request(
  id: SceneId,
  method: string,
  path: string,
  body: unknown,
  text: string,
  options?: { ordered?: true; idempotencyKey?: string | null },
): Promise<boolean> {
  const target = store.mutationTarget;
  if (!target || !scenes.has(id)) return false;
  let reload: Promise<void> | undefined;
  const send = async (): Promise<boolean> => {
    if (store.mutationTarget !== target) return false;
    const started = performance.now();
    let message: string | null = null;
    let conflict = false;
    try {
      await command(
        `/api/zones/${id}${path}`,
        method,
        body,
        target.instance,
        options?.idempotencyKey,
      );
    } catch (error) {
      message = errorMessage(error);
      conflict = isInstanceConflict(error);
    }
    if (store.mutationTarget !== target) return false;
    if (conflict) rejectMutationTarget(target);
    emit('sent', {
      id,
      verb: method,
      body: text,
      patch: null,
      elapsed: performance.now() - started,
      error: message,
    });
    if (message !== null) notify(message);
    reload = load();
    return message === null;
  };
  const succeeded = await (options?.ordered ? runSceneCommand(id, send) : send());
  await reload;
  return succeeded && store.mutationTarget === target;
}
