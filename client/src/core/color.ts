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
