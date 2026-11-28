// Decoded screenshots in device pixels and helpers to read them.
import { inflateSync } from 'node:zlib';

export type Box = { top: number; bottom: number; left: number; right: number };
export type Rgb = [number, number, number];

/** Largest channel difference between two colours. */
export const distance = (a: Rgb, b: Rgb): number =>
  Math.max(...a.map((value, i) => Math.abs(value - (b[i] ?? NaN))));

/** A decoded screenshot in device pixels, with helpers to map CSS coordinates into it. */
export class Shot {
  readonly width: number;
  readonly height: number;
  readonly data: Uint8Array;
  readonly dpr: number;
  readonly originX: number;
  readonly originY: number;
  readonly #channels: number;

  constructor(png: Buffer, dpr: number, origin: Box) {
    const { width, height, channels, data } = decodePng(png);
    this.width = width;
    this.height = height;
    this.data = data;
    this.#channels = channels;
    this.dpr = dpr;
    this.originX = origin.left;
    this.originY = origin.top;
  }

  x(css: number): number {
    return Math.round((css - this.originX) * this.dpr);
  }

  y(css: number): number {
    return Math.round((css - this.originY) * this.dpr);
  }

  rgb(x: number, y: number): Rgb {
    const i = (y * this.width + x) * this.#channels;
    return [this.data[i] ?? NaN, this.data[i + 1] ?? NaN, this.data[i + 2] ?? NaN];
  }
}

/** The raw 8-bit RGB or RGBA rows of a non-interlaced PNG, as the browser sends them. */
function decodePng(png: Buffer): {
  width: number;
  height: number;
  channels: number;
  data: Uint8Array;
} {
  let offset = 8;
  let width = 0;
  let height = 0;
  let channels = 0;
  const parts: Buffer[] = [];
  while (offset < png.length) {
    const length = png.readUInt32BE(offset);
    const type = png.toString('latin1', offset + 4, offset + 8);
    const chunk = png.subarray(offset + 8, offset + 8 + length);
    if (type === 'IHDR') {
      width = chunk.readUInt32BE(0);
      height = chunk.readUInt32BE(4);
      if (chunk[8] !== 8 || chunk[12] !== 0) throw new Error('unsupported PNG depth or interlace');
      channels = ({ 2: 3, 6: 4 } as Record<number, number>)[chunk[9] ?? -1] ?? 0;
      if (!channels) throw new Error(`unsupported PNG colour type ${String(chunk[9])}`);
    }
    if (type === 'IDAT') parts.push(chunk);
    offset += 12 + length;
  }
  const raw = inflateSync(Buffer.concat(parts));
  const stride = width * channels;
  const data = new Uint8Array(height * stride);
  const byte = (array: Uint8Array, index: number) => array[index] ?? 0;
  for (let y = 0; y < height; y++) {
    const filter = byte(raw, y * (stride + 1));
    const source = y * (stride + 1) + 1;
    const target = y * stride;
    for (let x = 0; x < stride; x++) {
      const a = x >= channels ? byte(data, target + x - channels) : 0;
      const b = y > 0 ? byte(data, target - stride + x) : 0;
      const c = x >= channels && y > 0 ? byte(data, target - stride + x - channels) : 0;
      let predictor = 0;
      if (filter === 1) predictor = a;
      else if (filter === 2) predictor = b;
      else if (filter === 3) predictor = (a + b) >> 1;
      else if (filter === 4) {
        const p = a + b - c;
        const pa = Math.abs(p - a);
        const pb = Math.abs(p - b);
        const pc = Math.abs(p - c);
        predictor = pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
      }
      data[target + x] = (byte(raw, source + x) + predictor) & 255;
    }
  }
  return { width, height, channels, data };
}

/** Rows (or columns) that carry ink in a region: contrast against `background` above `threshold`. */
export function inked(
  shot: Shot,
  region: Box,
  background: Rgb,
  axis: 'rows' | 'columns',
  threshold = 24,
): number[] {
  const result: number[] = [];
  const [outer0, outer1, inner0, inner1] =
    axis === 'rows'
      ? [region.top, region.bottom, region.left, region.right]
      : [region.left, region.right, region.top, region.bottom];
  for (let a = outer0; a < outer1; a++) {
    for (let b = inner0; b < inner1; b++) {
      const [x, y] = axis === 'rows' ? [b, a] : [a, b];
      if (distance(shot.rgb(x, y), background) > threshold) {
        result.push(a);
        break;
      }
    }
  }
  return result;
}

/** The first and last of a list. */
export const span = (values: number[]): [number, number] => [
  values[0] ?? NaN,
  values[values.length - 1] ?? NaN,
];
