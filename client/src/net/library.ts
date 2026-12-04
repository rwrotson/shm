// Library requests (presets, schedule): logged like patches; the state is reloaded afterwards.
import type { components } from '../core/generated/schema.js';
import type { SceneId } from '../core/types.ts';
import { scenes } from '../state/store.ts';
import { isValidationError, parseJson } from './http.ts';
import { mutate } from './mutation.ts';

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
  if (!scenes.has(id)) return skipped;
  return mutate<Result<T>>({
    queue: options.ordered ? id : null,
    log: id,
    method,
    url: `/api/zones/${id}${path}`,
    body,
    text,
    idempotencyKey: options.idempotencyKey,
    newInstanceRebuilds: false,
    dropWhenRetargeted: true,
    onReply: (response) => ({ ok: true, value: options.parse(response) }),
    onError: (error) => ({ ok: false, invalidInput: isValidationError(error) }),
    skipped,
  });
}
