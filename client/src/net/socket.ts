// State updates over the WebSocket; on close, or when the server goes quiet, the panel reconnects.
import type { StateMessage } from '../core/types.ts';
import { applyState, load, socketClosed } from './sync.ts';

const RECONNECT_MS = 1500;
// The server pings a quiet socket every 15 s. Without any frame for this long, the link is
// presumed dead (power loss or a dropped network sends no close), so the panel reconnects.
export const SILENCE_LIMIT_MS = 40_000;
// After a resume, a socket quiet for more than one ping interval (and its grace) missed frames
// while the page was suspended, so the panel reconnects at once.
export const RESUME_QUIET_MS = 20_000;
// While visible and connected, the panel also reads the state over HTTP this often, so it
// converges even if a frame was lost on a socket that still looks alive (mobile networks).
export const POLL_MS = 30_000;
// Returning to the page can fire visibilitychange, pageshow and focus together: one resync.
const RESUME_DEDUPE_MS = 1000;

let current: WebSocket | undefined;
let lastFrameAt = 0;
let watchdog: ReturnType<typeof setTimeout> | undefined;
let watchingVisibility = false;
let lastResumeAt = -Infinity;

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

// Background tabs throttle timers, and mobile browsers suspend pages (iOS restores them from the
// back-forward cache, often without visibilitychange); either may have missed updates.
function onResume(): void {
  if (document.visibilityState !== 'visible') return;
  const now = Date.now();
  if (now - lastResumeAt < RESUME_DEDUPE_MS) return;
  lastResumeAt = now;
  if (current && now - lastFrameAt >= RESUME_QUIET_MS) abandon(current);
  else checkSilence();
  void load();
}

function poll(): void {
  if (document.visibilityState === 'visible' && current?.readyState === WebSocket.OPEN) void load();
}

export function connect(): void {
  if (!watchingVisibility) {
    watchingVisibility = true;
    document.addEventListener('visibilitychange', onResume);
    for (const type of ['pageshow', 'focus', 'online']) window.addEventListener(type, onResume);
    setInterval(poll, POLL_MS);
  }
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const socket = new WebSocket(`${scheme}//${location.host}/api/ws`);
  current = socket;
  lastFrameAt = Date.now();
  checkSilence();
  socket.onmessage = (event) => {
    if (current !== socket || socket.readyState !== WebSocket.OPEN) return;
    lastFrameAt = Date.now();
    let message: (StateMessage & { type?: string }) | undefined;
    try {
      message = JSON.parse(event.data as string) as StateMessage & { type?: string };
    } catch {
      return; // ignore malformed update
    }
    if (message?.type === 'ping') return;
    // Outside the try: render errors must surface, not silently freeze the panel.
    if (typeof message?.mqtt_connected === 'boolean' && message.zones) applyState(message);
  };
  socket.onclose = () => closed(socket);
}
