// Requests include a deadline for receiving the response headers and reading its body.
import type { paths } from '../core/generated/schema.js';
import type { ScenePatch, SetupConfig, StateMessage } from '../core/types.ts';

type Patch = paths['/api/zones/{zone_id}']['patch'];
type PatchBody = Patch['requestBody']['content']['application/json'];
type PatchResponse = Patch['responses'][200]['content']['application/json'];

const HTTP_TIMEOUT_MS = 3000;

class RequestError extends Error {
  constructor(
    readonly kind: 'timeout' | 'network' | 'http',
    message: string,
  ) {
    super(message);
  }
}

export async function patchScene(id: string, patch: ScenePatch) {
  const body: PatchBody = patch;
  const { headers, text } = await command(`/api/zones/${id}`, 'PATCH', body);
  const scene = parseJson<PatchResponse>(text);
  return { instance: headers.get('X-SHM-Instance-ID'), revision: scene.revision };
}

export async function readConfig() {
  const { headers, text } = await fetchBody('/api/config', { cache: 'no-store' });
  return { config: parseJson<SetupConfig>(text), instance: headers.get('X-SHM-Instance-ID') };
}

export function readState(): Promise<StateMessage> {
  return getJson('/api/state');
}

export const errorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : 'Command failed';

export function command(url: string, method: string, body: unknown) {
  return fetchBody(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function getJson<T>(url: string): Promise<T> {
  const { text } = await fetchBody(url);
  return parseJson<T>(text);
}

function parseJson<T>(text: string): T {
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new RequestError('http', 'Invalid response from the light server');
  }
}

function failureDetail(text: string): string | undefined {
  let detail: unknown;
  try {
    detail = (JSON.parse(text) as { detail?: unknown } | null)?.detail;
  } catch {
    return undefined;
  }
  if (typeof detail === 'string') return detail;
  if (!Array.isArray(detail)) return undefined;
  const items = (detail as { loc?: unknown; msg?: unknown }[]).flatMap((item) => {
    if (typeof item?.msg !== 'string') return [];
    const location = Array.isArray(item.loc) ? item.loc.slice(1).map(String).join('.') : '';
    return [location ? `${location}: ${item.msg}` : item.msg];
  });
  return items.join('; ') || undefined;
}

async function fetchBody(url: string, options?: RequestInit) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), HTTP_TIMEOUT_MS);
  let response: Response;
  let text: string;
  try {
    response = await fetch(url, { ...options, signal: abort.signal });
    text = await response.text();
  } catch {
    if (abort.signal.aborted) throw new RequestError('timeout', 'Request timed out (3 s)');
    throw new RequestError('network', 'Network error reaching the light server');
  } finally {
    clearTimeout(timer);
  }
  if (!response.ok) {
    throw new RequestError('http', failureDetail(text) ?? `Request failed (${response.status})`);
  }
  return { headers: response.headers, text };
}
