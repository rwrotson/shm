import { describe, expect, it } from 'vitest';

import type { SceneState, StateMessage } from '../../../src/core/types.ts';
import { applyState } from '../../../src/net/sync.ts';
import { heldFields, localEdit, store } from '../../../src/state/store.ts';

const scene = (brightness: number): SceneState => ({
  id: 'a',
  name: 'A',
  kind: 'zigbee',
  devices: ['a_1'],
  active: ['a_1'],
  disabled: [],
  preset: null,
  power: true,
  hue: 0,
  saturation: 100,
  brightness,
  effect: null,
  velocity: 50,
  online: true,
  pending: false,
  error: null,
  revision: 0,
});

const message = (brightness: number): StateMessage => ({
  zones: { a: scene(brightness) },
  mqtt_connected: true,
});

describe('applyState', () => {
  it('keeps a held fader and a fresh local edit, and takes remote values otherwise', () => {
    store.ids = ['a'];
    store.states = null;
    applyState(message(10));
    heldFields.add('a:brightness');
    applyState(message(20));
    expect(store.states!.a.brightness).toBe(10);
    heldFields.clear();
    localEdit.set('a:brightness', Date.now());
    applyState(message(30));
    expect(store.states!.a.brightness).toBe(10);
    localEdit.set('a:brightness', Date.now() - 5000);
    applyState(message(40));
    expect(store.states!.a.brightness).toBe(40);
  });
});
