// Strip effects: the EFFECT fader is split into one equal zone per option, NULL first.
// Adding an effect is one entry in `effects` (plus a glyph); the option order follows its key order.
import type { Effect } from './types.ts';

const effects: Record<Exclude<Effect, null>, string> = {
  solid: 'Solid',
  rainbow: 'Rainbow',
  pulse: 'Pulse',
  chase: 'Chase',
};
export const effectOptions: Effect[] = [null, ...(Object.keys(effects) as Exclude<Effect, null>[])];
// Three-letter readouts of the CTRL columns (a column of a scene with several parts is too narrow for the names).
const effectCodes: Record<Exclude<Effect, null>, string> = {
  solid: 'SOL',
  rainbow: 'RBW',
  pulse: 'PLS',
  chase: 'CHS',
};
export const effectCode = (effect: Effect): string =>
  effect === null ? 'NUL' : effectCodes[effect];
export const effectName = (effect: Effect): string =>
  effect === null ? 'NULL' : effects[effect].toUpperCase();
// 12×12 pixel glyphs drawn over the colour square while an effect runs.
export const effectGlyphs: Record<Exclude<Effect, null>, string> = {
  solid: 'M3 3h6v6H3z',
  rainbow: 'M1 10V7h1V5h2V3h4v2h2v2h1v3H9V7H8V5H4v2H3v3zM4 10V8h1V7h2v1h1v2H6V9H5v1z',
  pulse: 'M1 5h1v2H1zM3 3h1v6H3zM5 1h2v10H5zM8 3h1v6H8zM10 5h1v2h-1z',
  chase: 'M1 5h2v2H1zM4 5h1v2H4zM6 2h2v2H6zM8 4h2v2H8zM10 6h1v1h-1zM8 7h2v2H8zM6 9h2v2H6z',
};
