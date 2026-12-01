// Requests to the light server. Failures become Errors with the server's `detail` when it sends one.

import type { paths } from '../core/generated/schema.js';
import type { ScenePatch, SetupConfig, StateMessage } from '../core/types.ts';

type PatchBody =
  paths['/api/zones/{zone_id}']['patch']['requestBody']['content']['application/json'];

export async function patchScene(id: string, patch: ScenePatch) {
  const body: PatchBody = patch;
  const response = await command(`/api/zones/${id}`, 'PATCH', body, 'any');
  const scene =
    (await response.json()) as paths['/api/zones/{zone_id}']['patch']['responses'][200]['content']['application/json'];
  return { instance: response.headers.get('X-SHM-Instance-ID'), revision: scene.revision };
}

export function readConfig(): Promise<SetupConfig> {
  return getJson('/api/config');
}

export function readState(): Promise<StateMessage> {
  return getJson('/api/state');
}

export const errorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : 'Command failed';

// A JSON command. `detail` "any" passes the server's detail on as it is (PATCH), "text" only a string detail.
export async function command(
  url: string,
  method: string,
  body: unknown,
  detail: 'any' | 'text',
): Promise<Response> {
  const response = await fetch(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const parsed = (await response.json().catch(() => ({}))) as { detail?: unknown };
    const fallback = `Request failed (${response.status})`;
    throw new Error(
      (detail === 'any'
        ? (parsed.detail ?? fallback)
        : typeof parsed.detail === 'string'
          ? parsed.detail
          : fallback) as string,
    );
  }
  return response;
}

async function getJson<T>(url: string): Promise<T> {
  const response = await fetch(url);
  if (!response.ok) throw new Error('Light server unavailable');
  return (await response.json()) as T;
}
