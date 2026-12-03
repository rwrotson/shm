// State updates over the WebSocket; on close the panel reconnects.
import type { StateMessage } from '../core/types.ts';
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
      const message = JSON.parse(event.data as string) as StateMessage;
      if (typeof message?.mqtt_connected === 'boolean' && message.zones) applyState(message);
    } catch {
      /* ignore malformed update */
    }
  };
  socket.onclose = () => {
    if (current !== socket) return;
    current = undefined;
    socketClosed();
    setTimeout(connect, RECONNECT_MS);
  };
}
