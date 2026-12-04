import { afterEach, describe, expect, it, vi } from 'vitest';

import { patchScene, readState } from '../../../src/net/http.ts';

function stall(signal: AbortSignal): Promise<never> {
  return new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), {
      once: true,
    });
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('HTTP request deadline', () => {
  it.each(['headers', 'body'])('times out while waiting for %s', async (phase) => {
    vi.useFakeTimers();
    const text = vi.fn();
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, { signal }: { signal: AbortSignal }) => {
        if (phase === 'headers') return stall(signal);
        text.mockImplementation(() => stall(signal));
        return Promise.resolve({ ok: true, text });
      }),
    );
    const settled = vi.fn();
    const result = patchScene('scene', { parts: { 1: { brightness: 42 } } }).catch(
      (error: unknown) => {
        settled(error);
        return error;
      },
    );
    await vi.advanceTimersByTimeAsync(2999);
    expect(settled).not.toHaveBeenCalled();
    expect(text).toHaveBeenCalledTimes(phase === 'body' ? 1 : 0);
    await vi.advanceTimersByTimeAsync(1);
    expect(await result).toMatchObject({
      kind: 'timeout',
      message: 'Request timed out (3 s)',
    });
  });

  it('distinguishes network errors, string detail and validation issues', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockRejectedValueOnce(new TypeError('Failed to fetch'))
        .mockResolvedValueOnce(
          Response.json({ detail: 'MQTT broker is unavailable' }, { status: 503 }),
        )
        .mockResolvedValueOnce(
          Response.json(
            {
              detail: [
                { loc: ['body', 'brightness'], msg: 'Input should be less than or equal to 100' },
              ],
            },
            { status: 422 },
          ),
        ),
    );
    await expect(readState()).rejects.toMatchObject({
      kind: 'network',
      message: 'Network error reaching the light server',
    });
    await expect(patchScene('scene', { parts: { 1: { brightness: 42 } } })).rejects.toMatchObject({
      kind: 'http',
      message: 'MQTT broker is unavailable',
    });
    await expect(patchScene('scene', { parts: { 1: { brightness: 101 } } })).rejects.toMatchObject({
      kind: 'http',
      message: 'brightness: Input should be less than or equal to 100',
    });
  });
});
