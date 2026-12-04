// Panel events: the state layer announces changes, the features draw them. Listeners run in the order
// they were added, synchronously.
import type { SceneChange, SceneEdits, SceneId, SetupConfig } from '../core/types.ts';

export type MutationTarget = { readonly instance: string | null };

export type PanelEvents = {
  // The setup config arrived or changed.
  setup: SetupConfig;
  // A state message was applied; `first` for the first snapshot of a layout.
  state: { first: boolean };
  // A scene or its card's UI state changed: draw it again.
  scene: SceneId;
  // A scene was changed here: the change to send.
  patch: { id: SceneId; edits: SceneEdits; target: MutationTarget };
  mutationTargetLost: undefined;
  // A scene was created here and the panel followed the rebuild.
  created: SceneId;
  release: undefined;
  // A command finished: a PATCH (`patch`) or a library request (`verb`, `body`).
  sent: {
    // The scene the command was for; null for a command without one (a new scene).
    id: SceneId | null;
    verb: string;
    body: string | null;
    // The local change by edit key (`parts.<n>.<field>` for part values).
    patch: SceneChange | null;
    elapsed: number;
    error: string | null;
  };
  // The connection to the light server.
  connection: { text: string; connected: boolean };
};

type Listener<T> = (value: T) => void;
const listeners: { [K in keyof PanelEvents]?: Listener<PanelEvents[K]>[] } = {};

export function on<K extends keyof PanelEvents>(
  event: K,
  listener: Listener<PanelEvents[K]>,
): void {
  ((listeners[event] ??= []) as Listener<PanelEvents[K]>[]).push(listener);
}

export function emit<K extends keyof PanelEvents>(event: K, value: PanelEvents[K]): void {
  for (const listener of listeners[event] ?? []) listener(value);
}
