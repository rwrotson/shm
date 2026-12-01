import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createThrottle } from '../../../src/net/throttle.ts';

type Patch = { brightness?: number; hue?: number };

describe('createThrottle', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const setup = () => {
    const sent: [string, Patch, number][] = [];
    const releases = new Map<string, () => void>();
    let hold = false;
    const send = (key: string, patch: Patch): Promise<void> => {
      sent.push([key, patch, Date.now()]);
      return hold ? new Promise((resolve) => releases.set(key, resolve)) : Promise.resolve();
    };
    const queue = createThrottle<string, Patch>(send, 40, () => Date.now());
    return {
      sent,
      enqueue: (key: string, patch: Patch) => queue.enqueue(key, patch),
      hold: (value: boolean) => (hold = value),
      release: (key: string) => releases.get(key)?.(),
    };
  };

  it('sends the first change at once and the latest one last, at most once per interval', async () => {
    const { sent, enqueue } = setup();
    const start = Date.now();
    enqueue('a', { brightness: 1 });
    expect(sent).toEqual([['a', { brightness: 1 }, start]]);
    for (let value = 2; value <= 10; value += 1) {
      await vi.advanceTimersByTimeAsync(10);
      enqueue('a', { brightness: value, ...(value === 5 ? { hue: 7 } : {}) });
    }
    await vi.advanceTimersByTimeAsync(100);
    const times = sent.map(([, , time]) => time - start);
    expect(times).toEqual([0, 40, 80, 120]);
    // Changes in between are merged; the latest values win.
    expect(sent.at(-1)![1]).toEqual({ brightness: 10 });
    expect(sent[1][1]).toEqual({ brightness: 4 });
    expect(sent[2][1]).toEqual({ brightness: 8, hue: 7 });
  });

  it('keeps one request in flight per key', async () => {
    const { sent, enqueue, hold, release } = setup();
    hold(true);
    enqueue('a', { brightness: 1 });
    await vi.advanceTimersByTimeAsync(100);
    enqueue('a', { brightness: 2 });
    enqueue('b', { hue: 3 });
    await vi.advanceTimersByTimeAsync(100);
    // Scene b is independent; a waits for its request.
    expect(sent.map(([key, patch]) => [key, patch])).toEqual([
      ['a', { brightness: 1 }],
      ['b', { hue: 3 }],
    ]);
    hold(false);
    release('a');
    await vi.advanceTimersByTimeAsync(0);
    expect(sent.at(-1)!.slice(0, 2)).toEqual(['a', { brightness: 2 }]);
  });
});
