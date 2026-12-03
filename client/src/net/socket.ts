// State updates over the WebSocket; on close, or when the server goes quiet, the panel reconnects.
import type { StateMessage } from '../core/types.ts';
import { applyState, load, socketClosed } from './sync.ts';

const RECONNECT_MS = 1500;
// The server pings a quiet socket every 15 s. Without any frame for this long, the link is
// presumed dead (power loss or a dropped network sends no close), so the panel reconnects.
export const SILENCE_LIMIT_MS = 40_000;

let current: WebSocket | undefined;
let lastFrameAt = 0;
let watchdog: ReturnType<typeof setTimeout> | undefined;
let watchingVisibility = false;

function closed(socket: WebSocket): void {
  if (current !== socket) return;
  current = undefined;
  clearTimeout(watchdog);
  socketClosed();
  setTimeout(connect, RECONNECT_MS);
}

// A half-open socket may not fire `close` for minutes, so reconnect without waiting for it.
function abandon(socket: WebSocket): void {
  socket.onmessage = null;
  socket.onclose = null;
  socket.close();
  closed(socket);
}

function checkSilence(): void {
  const socket = current;
  if (!socket) return;
  clearTimeout(watchdog);
  const quiet = Date.now() - lastFrameAt;
  if (quiet >= SILENCE_LIMIT_MS) abandon(socket);
  else watchdog = setTimeout(checkSilence, SILENCE_LIMIT_MS - quiet);
}

function onVisible(): void {
  if (document.visibilityState !== 'visible') return;
  // Background tabs throttle timers and may have missed updates.
  checkSilence();
  void load();
}

export function connect(): void {
  if (!watchingVisibility) {
    watchingVisibility = true;
    document.addEventListener('visibilitychange', onVisible);
  }
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const socket = new WebSocket(`${scheme}//${location.host}/api/ws`);
  current = socket;
  lastFrameAt = Date.now();
  checkSilence();
  socket.onmessage = (event) => {
    if (current !== socket || socket.readyState !== WebSocket.OPEN) return;
    lastFrameAt = Date.now();
    try {
      const message = JSON.parse(event.data as string) as StateMessage & { type?: string };
      if (message?.type === 'ping') return;
      if (typeof message?.mqtt_connected === 'boolean' && message.zones) applyState(message);
    } catch {
      /* ignore malformed update */
    }
  };
  socket.onclose = () => closed(socket);
}
