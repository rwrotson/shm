// Library requests (presets, schedule): logged like patches; the state is reloaded afterwards.
import type { SceneId } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit } from '../state/events.ts';
import { store } from '../state/store.ts';
import { command, errorMessage } from './http.ts';
import { load } from './sync.ts';

export async function request(
  id: SceneId,
  method: string,
  path: string,
  body: unknown,
  text: string,
): Promise<boolean> {
  const setup = store.setup;
  const started = performance.now();
  try {
    await command(`/api/zones/${id}${path}`, method, body);
    if (store.setup !== setup) return false;
    emit('sent', {
      id,
      verb: method,
      body: text,
      patch: null,
      elapsed: performance.now() - started,
      error: null,
    });
    return true;
  } catch (error) {
    if (store.setup !== setup) return false;
    const message = errorMessage(error);
    emit('sent', {
      id,
      verb: method,
      body: text,
      patch: null,
      elapsed: performance.now() - started,
      error: message,
    });
    notify(message);
    return false;
  } finally {
    if (store.setup === setup) await load();
  }
}
