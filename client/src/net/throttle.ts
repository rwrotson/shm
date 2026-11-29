// Merges changes per key and sends them rate-limited: the first change goes out at once, later ones
// at most once per interval, with one request in flight per key; the latest values always go out last.
type Queue<P> = {
  pending: P | null;
  timer: ReturnType<typeof setTimeout> | undefined;
  inFlight: boolean;
  lastSent: number;
};

export function createThrottle<K, P extends object>(
  send: (key: K, patch: P) => Promise<void>,
  intervalMs: number,
  now: () => number = () => performance.now(),
): (key: K, patch: P) => void {
  const queues = new Map<K, Queue<P>>();
  const queueOf = (key: K): Queue<P> => {
    let queue = queues.get(key);
    if (!queue) {
      queue = { pending: null, timer: undefined, inFlight: false, lastSent: -Infinity };
      queues.set(key, queue);
    }
    return queue;
  };

  async function flush(key: K, queue: Queue<P>): Promise<void> {
    const patch = queue.pending!;
    queue.pending = null;
    queue.inFlight = true;
    queue.lastSent = now();
    try {
      await send(key, patch);
    } finally {
      queue.inFlight = false;
      schedule(key, queue);
    }
  }

  function schedule(key: K, queue: Queue<P>): void {
    if (queue.inFlight || queue.timer !== undefined || !queue.pending) return;
    const wait = queue.lastSent + intervalMs - now();
    if (wait <= 0) {
      void flush(key, queue);
      return;
    }
    queue.timer = setTimeout(() => {
      queue.timer = undefined;
      schedule(key, queue);
    }, wait);
  }

  return (key, patch) => {
    const queue = queueOf(key);
    queue.pending = { ...queue.pending, ...patch };
    schedule(key, queue);
  };
}
