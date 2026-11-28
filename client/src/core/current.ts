// Mirrors server/src/app/devices/strip.py so the PSU meter estimates the same current as the strip agent.
import { hsvToRgb } from './color.ts';
import type { SceneState } from './types.ts';

const PIXEL_IDLE_MA = 1;
const CHANNEL_FULL_MA = 20;

// Effect phase speed: also the colour square's flicker rate.
export const effectRate = (velocity: number): number => 0.15 + velocity * 0.025;

export function stripCurrentMa(state: SceneState, count: number, seconds: number): number {
  if (!state.power) return count * PIXEL_IDLE_MA;
  const phase = seconds * effectRate(state.velocity);
  let brightness = state.brightness / 100;
  if (state.effect === 'pulse')
    brightness *= 0.15 + (0.85 * (1 + Math.sin(phase * Math.PI * 2))) / 2;
  let channels = 0;
  for (let index = 0; index < count; index++) {
    const factor =
      state.effect === 'chase' && (((index / count - phase / 8) % 1) + 1) % 1 >= 0.12
        ? 0
        : brightness;
    if (factor === 0) continue;
    const hue = state.hue + (state.effect === 'rainbow' ? (index * 360) / count + phase * 30 : 0);
    const [r, g, b] = hsvToRgb(hue, state.saturation);
    channels += Math.round(r * factor) + Math.round(g * factor) + Math.round(b * factor);
  }
  return count * PIXEL_IDLE_MA + (channels * CHANNEL_FULL_MA) / 255;
}
