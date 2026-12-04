// Mirrors the reference current estimate in server/src/shm/devices/strip.py: each strip renders
// with the values of its part (`render_strip`), and the scene is the sum of its strips.
import { hsvToRgb } from './color.ts';
import { partValues } from './parts.ts';
import type { PartState, SceneState, StripSceneConfig } from './types.ts';

const PIXEL_IDLE_MA = 1;
const CHANNEL_FULL_MA = 20;

// Effect phase speed: also the colour square's flicker rate.
export const effectRate = (velocity: number): number => 0.15 + velocity * 0.025;

// One strip of `count` LEDs showing a part's values.
export function stripCurrentMa(
  power: boolean,
  values: Required<PartState>,
  count: number,
  seconds: number,
): number {
  if (!power) return count * PIXEL_IDLE_MA;
  const phase = seconds * effectRate(values.velocity);
  let brightness = values.brightness / 100;
  if (values.effect === 'pulse')
    brightness *= 0.15 + (0.85 * (1 + Math.sin(phase * Math.PI * 2))) / 2;
  let channels = 0;
  for (let index = 0; index < count; index++) {
    const factor =
      values.effect === 'chase' && (((index / count - phase / 8) % 1) + 1) % 1 >= 0.12
        ? 0
        : brightness;
    if (factor === 0) continue;
    const hue = values.hue + (values.effect === 'rainbow' ? (index * 360) / count + phase * 30 : 0);
    const [r, g, b] = hsvToRgb(hue, values.saturation);
    channels += Math.round(r * factor) + Math.round(g * factor) + Math.round(b * factor);
  }
  return count * PIXEL_IDLE_MA + (channels * CHANNEL_FULL_MA) / 255;
}

// A strip scene: every strip with the values of the part that holds it.
export function sceneCurrentMa(
  state: Pick<SceneState, 'power' | 'parts'>,
  scene: Pick<StripSceneConfig, 'strips' | 'subscenes'>,
  seconds: number,
): number {
  return scene.strips.reduce((sum, strip) => {
    const part = scene.subscenes.findIndex((devices) => devices.includes(strip.id)) + 1;
    return sum + stripCurrentMa(state.power, partValues(state, part || 1), strip.leds, seconds);
  }, 0);
}
