// The panel's copy of the server state: the setup once, then every state message (GET /api/state and
// the WebSocket), merged so that fields changed here in the last second, or whose fader is held, keep
// their local value.
import type { Field, SetupConfig, StateMessage } from '../core/types.ts';
import { EMPTY_LIBRARY } from '../core/types.ts';
import { notify } from '../ui/toast.ts';
import { emit } from '../state/events.ts';
import { applySetupConfig, heldFields, localEdit, store } from '../state/store.ts';
import { getJson } from './http.ts';

// A field changed here ignores remote values for this long.
const LOCAL_EDIT_MS = 1000;
const SYNCED_FIELDS: Field[] = [
  'power',
  'hue',
  'saturation',
  'brightness',
  'effect',
  'velocity',
  'active',
  'disabled',
];

function applySetup(config: SetupConfig): void {
  applySetupConfig(config);
  emit('setup', config);
}

export function applyState(message: StateMessage): void {
  store.brokerOnline = message.mqtt_connected;
  emit('connection', {
    text: store.brokerOnline ? 'CONNECTED' : 'DISCONNECTED',
    connected: store.brokerOnline,
  });
  const { ids } = store;
  // A server without per-lamp control lights every lamp and has no library.
  for (const id of ids) {
    message.zones[id].active ??= [...message.zones[id].devices];
    message.zones[id].disabled ??= [];
    message.zones[id].preset ??= null;
  }
  store.library = message.library ?? EMPTY_LIBRARY;
  const first = !store.states;
  if (!store.states) {
    store.states = message.zones;
  } else {
    for (const id of ids) {
      const remote = message.zones[id];
      const current = store.states[id];
      for (const key of SYNCED_FIELDS) {
        const local = `${id}:${key}`;
        if (!heldFields.has(local) && Date.now() - (localEdit.get(local) ?? 0) > LOCAL_EDIT_MS) {
          (current as unknown as Record<string, unknown>)[key] = remote[key];
        }
      }
      current.online = remote.online;
      current.pending = remote.pending;
      current.error = remote.error;
      current.revision = remote.revision;
      current.preset = remote.preset;
    }
  }
  emit('state', { first });
}

export async function load(): Promise<void> {
  try {
    if (!store.setup) applySetup(await getJson<SetupConfig>('/api/config'));
    applyState(await getJson<StateMessage>('/api/state'));
  } catch {
    notify('Light server unavailable');
  }
}
