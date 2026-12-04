// PSU: the estimated current of the [psu] strip scenes on a 0–meter_max scale, with ticks at the strips'
// current limits and the supply rating (placed by the scale observer). Hidden without a [psu].
import { markup } from '../ui/html.ts';
import { sceneCurrentMa } from '../core/current.ts';
import type { Effect, PsuConfig, SceneId, StripSceneConfig } from '../core/types.ts';
import { observeScale, relayoutScale } from '../ui/scale-observer.ts';
import { on } from '../state/events.ts';
import { names, scenes, store } from '../state/store.ts';

const UPDATE_MS = 100;

const ANIMATED_EFFECTS: ReadonlySet<Exclude<Effect, null>> = new Set<Exclude<Effect, null>>([
  'pulse',
  'chase',
  'rainbow',
]);

// The server accepts only strip scenes in [psu].
const fedScene = (id: SceneId): StripSceneConfig => scenes.get(id) as StripSceneConfig;

export function createPsu(psu: HTMLElement): void {
  observeScale(psu.querySelector<HTMLElement>('.psu-well')!);
  const refresh = (): void => updatePsu(psu);
  on('setup', (config) => {
    renderPsu(psu, config.psu);
    refresh();
  });
  on('state', refresh);
  on('scene', refresh);
}

// The 100 ms timer runs only while a fed scene is on with an effect that varies with time.
let timer: number | undefined;
const written = { fill: '', over: false, total: '', split: '' };

function setTimer(psu: HTMLElement, animated: boolean): void {
  if (animated && timer === undefined) timer = setInterval(() => updatePsu(psu), UPDATE_MS);
  else if (!animated && timer !== undefined) {
    clearInterval(timer);
    timer = undefined;
  }
}

function renderPsu(psu: HTMLElement, config: PsuConfig | null): void {
  psu.hidden = config === null;
  if (!config) return;
  const meter = psu.querySelector<HTMLElement>('.psu-meter')!;
  const limits = config.scenes
    .map((id) => fedScene(id).current_limit_ma)
    .filter((ma): ma is number => !!ma && ma < config.rating_ma);
  const ticks = [...new Set([...limits, config.rating_ma])].sort((a, b) => a - b);
  meter.dataset.scaleMax = String(config.meter_max_ma);
  meter.innerHTML = markup`<span class="psu-track"></span>${ticks
    .map(
      (ma) =>
        markup`<span class="psu-tick" data-boundary="${ma}" style="--at: ${(ma / config.meter_max_ma) * 100}%"><i>${+(ma / 1000).toFixed(1)}A</i></span>`,
    )
    .join('')}`;
  // The row may have been laid out before the ticks existed; place them in the gaps now.
  relayoutScale(psu.querySelector<HTMLElement>('.psu-well')!);
}

function updatePsu(psu: HTMLElement): void {
  const config = store.setup?.psu;
  const { states } = store;
  if (!states || !config) {
    setTimer(psu, false);
    return;
  }
  setTimer(
    psu,
    config.scenes.some((id) => {
      const { power, parts } = states[id];
      return power && parts.some(({ effect }) => !!effect && ANIMATED_EFFECTS.has(effect));
    }),
  );
  const seconds = performance.now() / 1000;
  // Each fed strip scene, capped by its configured current limit.
  const parts = config.scenes.map((id) => {
    const scene = fedScene(id);
    const ma = sceneCurrentMa(states[id], scene, seconds);
    return { id, ma: scene.current_limit_ma ? Math.min(ma, scene.current_limit_ma) : ma };
  });
  const total = parts.reduce((sum, part) => sum + part.ma, 0);
  const fill = `${Math.min(1, total / config.meter_max_ma) * 100}%`;
  if (fill !== written.fill) psu.style.setProperty('--fill', (written.fill = fill));
  const over = total > config.rating_ma;
  if (over !== written.over) psu.classList.toggle('is-over', (written.over = over));
  const totalText = `${over ? 'OVER' : 'EST'} ${(total / 1000).toFixed(2)} A`;
  if (totalText !== written.total)
    psu.querySelector<HTMLElement>('.psu-total')!.textContent = written.total = totalText;
  // The supply may feed no scene at all.
  const split =
    parts.map((part) => `${names.get(part.id)} ${(part.ma / 1000).toFixed(2)}`).join(' · ') ||
    'NO SCENES';
  if (split !== written.split)
    psu.querySelector<HTMLElement>('.psu-split')!.textContent = written.split = split;
}
