// Merges changes per key and sends them rate-limited: the first change goes out at once, later ones
// at most once per interval, with one request in flight per key. Isolated patches and commands
// split batches and run in the same order as the surrounding edits.
type Entry<P> = { patch: P; isolated: boolean } | { run: () => Promise<void>; cancel: () => void };
type Queue<P> = {
  pending: Entry<P>[];
  timer: ReturnType<typeof setTimeout> | undefined;
  inFlight: boolean;
  lastSent: number;
};

export function createThrottle<K, P extends object>(
  send: (key: K, patch: P) => Promise<void>,
  intervalMs: number,
  now: () => number = () => performance.now(),
  merge: (previous: P, next: P) => P = (previous, next) => ({ ...previous, ...next }),
) {
  const queues = new Map<K, Queue<P>>();
  const queueOf = (key: K): Queue<P> => {
    let queue = queues.get(key);
    if (!queue) {
      queue = { pending: [], timer: undefined, inFlight: false, lastSent: -Infinity };
      queues.set(key, queue);
    }
    return queue;
  };

  async function flush(key: K, queue: Queue<P>, entry: Entry<P>): Promise<void> {
    queue.pending.shift();
    queue.inFlight = true;
    try {
      if ('patch' in entry) {
        queue.lastSent = now();
        await send(key, entry.patch);
      } else {
        await entry.run();
      }
    } finally {
      queue.inFlight = false;
      schedule(key, queue);
    }
  }

  function schedule(key: K, queue: Queue<P>): void {
    const entry = queue.pending[0];
    if (queue.inFlight || queue.timer !== undefined || !entry) return;
    const wait = 'patch' in entry ? queue.lastSent + intervalMs - now() : 0;
    if (wait <= 0) {
      void flush(key, queue, entry);
      return;
    }
    queue.timer = setTimeout(() => {
      queue.timer = undefined;
      schedule(key, queue);
    }, wait);
  }

  return {
    enqueue(this: void, key: K, patch: P, { isolated = false } = {}): void {
      const queue = queueOf(key);
      const last = queue.pending.at(-1);
      if (!isolated && last && 'patch' in last && !last.isolated) {
        last.patch = merge(last.patch, patch);
      } else {
        queue.pending.push({ patch, isolated });
      }
      schedule(key, queue);
    },
    run<T>(this: void, key: K, command: () => Promise<T>, canceled: T): Promise<T> {
      const queue = queueOf(key);
      return new Promise<T>((resolve, reject) => {
        queue.pending.push({
          cancel: () => resolve(canceled),
          run: async () => {
            try {
              resolve(await command());
            } catch (error) {
              reject(error instanceof Error ? error : new Error(String(error)));
            }
          },
        });
        schedule(key, queue);
      });
    },
    clear(this: void): void {
      for (const queue of queues.values()) {
        clearTimeout(queue.timer);
        for (const entry of queue.pending.splice(0)) {
          if ('cancel' in entry) entry.cancel();
        }
      }
      queues.clear();
    },
  };
}
