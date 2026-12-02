// Library requests (presets, schedule): logged like patches; the state is reloaded afterwards.
import type { components } from '../core/generated/schema.js';
import type { SceneId } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit } from '../state/events.ts';
import { scenes, store } from '../state/store.ts';
import { command, errorMessage, isInstanceConflict, isValidationError, parseJson } from './http.ts';
import { runSceneCommand } from './patch-queue.ts';
import { load, rejectMutationTarget } from './sync.ts';

type Options = { ordered?: true; idempotencyKey?: string | null };
type Result<T> = { ok: true; value: T } | { ok: false; invalidInput?: boolean };
const skipped = { ok: false } as const;

export async function request(
  id: SceneId,
  method: string,
  path: string,
  body: unknown,
  text: string,
  options?: Options,
): Promise<boolean> {
  const result = await sendRequest(id, method, path, body, text, {
    ...options,
    parse: () => undefined,
  });
  return result.ok;
}

export function createScheduleEntry(
  id: SceneId,
  body: components['schemas']['ScheduleEntryInput'],
  text: string,
  key: string,
): Promise<Result<string>> {
  return sendRequest(id, 'POST', '/schedule', body, text, {
    idempotencyKey: key,
    parse: (response) => {
      const entry = parseJson<Partial<components['schemas']['ScheduleEntry']> | null>(response);
      if (typeof entry?.id !== 'string' || !entry.id)
        throw new Error('Invalid response from the light server');
      return entry.id;
    },
  });
}

async function sendRequest<T>(
  id: SceneId,
  method: string,
  path: string,
  body: unknown,
  text: string,
  options: Options & { parse: (text: string) => T },
): Promise<Result<T>> {
  const target = store.mutationTarget;
  if (!target || !scenes.has(id)) return skipped;
  let reload: Promise<void> | undefined;
  const send = async (): Promise<Result<T>> => {
    if (store.mutationTarget !== target) return skipped;
    const started = performance.now();
    let message: string | null = null;
    let conflict = false;
    let result: Result<T>;
    try {
      const { text: response } = await command(
        `/api/zones/${id}${path}`,
        method,
        body,
        target.instance,
        options.idempotencyKey,
      );
      result = { ok: true, value: options.parse(response) };
    } catch (error) {
      message = errorMessage(error);
      conflict = isInstanceConflict(error);
      result = { ok: false, invalidInput: isValidationError(error) };
    }
    if (store.mutationTarget !== target) return skipped;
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
    return result;
  };
  const result = await (options.ordered ? runSceneCommand(id, send, skipped) : send());
  await reload;
  return store.mutationTarget === target ? result : skipped;
}
