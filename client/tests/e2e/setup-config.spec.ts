// The panel draws the setup it is served (GET /api/config), never scenes of its own: scene order,
// numbers, titles, strip/Zigbee controls, the PSU meter and its split; the KEYS menu names no scene.
import { assert, assertEquals } from '../support/assert.ts';
import { eachPanel } from '../support/fixtures.ts';

type Drawn = {
  cards: { zone: string; number: string; title: string; effect: boolean; mask: boolean }[];
  split: string;
  ticks: string[];
  boundaries: number[];
  psuHidden: boolean;
  keys: string[];
};

// The KEYS menu in full: shortcuts and controls only.
const KEYS = [
  'KEYS',
  'NEW SCENE',
  'SCENE',
  'POWER',
  'HUE',
  'SATURATION',
  'BRIGHTNESS',
  'EFFECT',
  'VELOCITY',
  'MASK',
  'LAMP MODE',
  'LAMP IN MASK',
  'LAMP RESET',
  'PARAMETER',
  'COLUMN / SCENE',
  'ADJUST',
  'MOVE LAMP',
  'DEVICE PART',
  'ADJUST',
  'CLOSE',
];

eachPanel('setup config: scenes, PSU and KEYS come from /api/config', [1440], [1], async (page) => {
  const config = await page.setupConfig();
  // Wait for the PSU estimate (updated every 100 ms).
  await new Promise((resolve) => setTimeout(resolve, 250));
  const drawn = await page.evaluate<Drawn>(`(() => ({
      cards: [...document.querySelectorAll(".scene-card")].map(card => ({
        zone: card.dataset.scene, number: card.querySelector(".scene-number").textContent.trim(), title: card.querySelector("h2").textContent.trim(),
        effect: !!card.querySelector("input[data-field=effect]"), mask: !!card.querySelector("input[data-field=mask]"),
      })),
      split: document.querySelector(".psu-split").textContent,
      ticks: [...document.querySelectorAll(".psu-tick")].map(tick => tick.textContent),
      boundaries: [...document.querySelectorAll(".psu-tick")].map(tick => Number(tick.dataset.boundary)),
      psuHidden: document.querySelector("#psu").hidden,
      keys: [...document.querySelectorAll("#keymap dd")].map(dd => dd.textContent),
    }))()`);

  assertEquals(
    drawn.cards,
    config.scenes.map((scene, i) => ({
      zone: scene.id,
      number: `0${i + 1}`,
      title: scene.name.toUpperCase(),
      effect: scene.kind === 'strip',
      mask: scene.kind === 'zigbee',
    })),
    'cards follow the config',
  );

  const psu = config.psu!;
  assert(!drawn.psuHidden, 'PSU is shown when the setup has one');
  const names = psu.scenes.map((id) =>
    config.scenes.find((scene) => scene.id === id)!.name.toUpperCase(),
  );
  const pattern = new RegExp(`^${names.map((name) => `${name} \\d+\\.\\d\\d`).join(' · ')}$`);
  assert(pattern.test(drawn.split), `PSU split "${drawn.split}" must name ${names.join(', ')}`);
  const limits = psu.scenes
    .map((id) => config.scenes.find((scene) => scene.id === id))
    .map((scene) => (scene?.kind === 'strip' ? scene.current_limit_ma : null))
    .filter((ma) => ma && ma < psu.rating_ma);
  assertEquals(
    drawn.boundaries,
    [...new Set([...(limits as number[]), psu.rating_ma])].sort((a, b) => a - b),
    'PSU ticks',
  );
  assertEquals(
    drawn.ticks,
    drawn.boundaries.map((ma) => `${ma / 1000}A`),
    'PSU tick labels',
  );

  assertEquals(drawn.keys, KEYS, 'KEYS lists controls only');
  for (const scene of config.scenes) {
    for (const word of scene.name.toUpperCase().split(/\s+/)) {
      assert(
        !drawn.keys.some((text) => text.split(/\W+/).includes(word)),
        `KEYS mentions scene name ${word}`,
      );
    }
  }
});
