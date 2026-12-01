// HSV (hue in degrees, saturation 0–100, full value) to sRGB.
export function hsvToRgb(hue: number, saturation: number): [number, number, number] {
  const chroma = saturation / 100;
  const h = ((hue % 360) + 360) % 360;
  const x = chroma * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = 1 - chroma;
  const pairs: [number, number, number][] = [
    [chroma, x, 0],
    [x, chroma, 0],
    [0, chroma, x],
    [0, x, chroma],
    [x, 0, chroma],
    [chroma, 0, x],
  ];
  return pairs[Math.min(5, Math.floor(h / 60))].map((v) => Math.round((v + m) * 255)) as [
    number,
    number,
    number,
  ];
}

export function hsvToHex(hue: number, saturation: number): string {
  return `#${hsvToRgb(hue, saturation)
    .map((v) => v.toString(16).padStart(2, '0'))
    .join('')}`;
}

// Zigbee white: at saturation 0 a Zigbee scene lights its lamps' white LEDs and hue sets their
// colour temperature, warmest at hue 0, coolest at the top of the hue scale (MIDI position 127).
// The same mapping as color_temp in server/src/shm/devices/adapters.py.
export const WARMEST_MIRED = 500;
export const COOLEST_MIRED = 153;
const HUE_TOP = (127 * 360) / 128;

export const isWhite = (zigbee: boolean, saturation: number): boolean => zigbee && saturation === 0;

export function whiteMired(hue: number): number {
  const share = Math.min(Math.max(hue / HUE_TOP, 0), 1);
  return Math.round(WARMEST_MIRED - (WARMEST_MIRED - COOLEST_MIRED) * share);
}

// Approximate sRGB of a colour temperature (Tanner Helland's fit, 1000–40000 K).
export function kelvinToRgb(kelvin: number): [number, number, number] {
  const t = kelvin / 100;
  const red = t <= 66 ? 255 : 329.698727446 * (t - 60) ** -0.1332047592;
  const green =
    t <= 66
      ? 99.4708025861 * Math.log(t) - 161.1195681661
      : 288.1221695283 * (t - 60) ** -0.0755148492;
  const blue = t >= 66 ? 255 : t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  return [red, green, blue].map((v) => Math.round(Math.min(Math.max(v, 0), 255))) as [
    number,
    number,
    number,
  ];
}

const toHex = (rgb: number[]): string =>
  `#${rgb.map((v) => v.toString(16).padStart(2, '0')).join('')}`;

// The colour a scene shows: its hue and saturation, or its white for a Zigbee scene at saturation 0.
export function sceneHex(zigbee: boolean, hue: number, saturation: number): string {
  return isWhite(zigbee, saturation)
    ? toHex(kelvinToRgb(1e6 / whiteMired(hue)))
    : hsvToHex(hue, saturation);
}
