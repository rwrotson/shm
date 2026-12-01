// Library requests (presets, schedule): logged like patches; the state is reloaded afterwards.
import type { SceneId } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit } from '../state/events.ts';
import { store } from '../state/store.ts';
import { command, errorMessage } from './http.ts';
import { runSceneCommand } from './patch-queue.ts';
import { load } from './sync.ts';

export async function request(
  id: SceneId,
  method: string,
  path: string,
  body: unknown,
  text: string,
  options?: { ordered: true },
): Promise<boolean> {
  const setup = store.setup;
  async function send(): Promise<boolean> {
    if (store.setup !== setup) return false;
    const started = performance.now();
    let message: string | null = null;
    try {
      await command(`/api/zones/${id}${path}`, method, body);
    } catch (error) {
      message = errorMessage(error);
    }
    if (store.setup !== setup) return false;
    emit('sent', {
      id,
      verb: method,
      body: text,
      patch: null,
      elapsed: performance.now() - started,
      error: message,
    });
    if (message !== null) notify(message);
    return message === null;
  }
  try {
    return await (options?.ordered ? runSceneCommand(id, send) : send());
  } finally {
    if (store.setup === setup) await load();
  }
}
