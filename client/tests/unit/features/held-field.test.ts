import { afterEach, describe, expect, it, vi } from 'vitest';

import type { PartState, SceneState } from '../../../src/core/types.ts';
import { sceneState, setupConfig, stateMessage } from '../../support/state.ts';

const remote = (overrides: Partial<SceneState> & Partial<PartState>, sequence: number) =>
  stateMessage({ zones: { a: sceneState(overrides) }, sequence });

async function setup() {
  vi.resetModules();
  return {
    ...(await import('../../../src/features/scenes/faders.ts')),
    ...(await import('../../../src/net/sync.ts')),
    ...(await import('../../../src/state/store.ts')),
  };
}

afterEach(() => {
  vi.useRealTimers();
});

describe('held fader field', () => {
  it('names the field a pressed fader edits: active for MASK, lamps for a LAMP mode fader', async () => {
    const { applySetupConfig, applyState, cardState, heldField } = await setup();
    applySetupConfig(setupConfig);
    applyState(remote({}, 1));
    expect(heldField('a', 'mask')).toBe('active');
    expect(heldField('a', 'hue')).toBe('parts.1.hue');
    cardState('a').lampMode = true;
    expect(heldField('a', 'hue')).toBe('lamps');
    expect(heldField('a', 'brightness')).toBe('lamps');
    expect(heldField('a', 'velocity')).toBe('parts.1.velocity');
  });

  it('keeps the edited lamp while its fader is held still and lets a remote scene hue through', async () => {
    const s = await setup();
    const { applySetupConfig, applyState, cardState, changeScene, finishEdits, heldField } = s;
    const { heldFields, localEdits, store } = s;
    vi.useFakeTimers();
    applySetupConfig(setupConfig);
    applyState(remote({ hue: 10 }, 1));
    cardState('a').lampMode = true;
    heldFields.add(`a:${heldField('a', 'hue')}`);
    changeScene('a', { lamps: { a_1: { hue: 50 } } });
    finishEdits('a', localEdits.get('a')!, { instance: 'first', revision: 1 });
    // Held still past the local-edit grace; another panel changes the lamp and the scene hue.
    await vi.advanceTimersByTimeAsync(1500);
    applyState(remote({ hue: 99, lamps: { a_1: { hue: 70 } }, revision: 2 }, 2));
    expect(store.states?.a.lamps).toEqual({ a_1: { hue: 50 } });
    expect(store.states?.a.parts[0]!.hue).toBe(99);
  });
});
