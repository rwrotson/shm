// State updates over the WebSocket; on close the panel reconnects.
import type { StateMessage } from '../core/types.ts';
import { emit } from '../state/events.ts';
import { applyState, socketClosed } from './sync.ts';

const RECONNECT_MS = 1500;
let current: WebSocket | undefined;

export function connect(): void {
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const socket = new WebSocket(`${scheme}//${location.host}/api/ws`);
  current = socket;
  socket.onmessage = (event) => {
    if (current !== socket || socket.readyState !== WebSocket.OPEN) return;
    try {
      applyState(JSON.parse(event.data as string) as StateMessage);
    } catch {
      /* ignore malformed update */
    }
  };
  socket.onclose = () => {
    if (current !== socket) return;
    current = undefined;
    socketClosed();
    emit('connection', { text: 'RECONNECTING', connected: false });
    setTimeout(connect, RECONNECT_MS);
  };
}
