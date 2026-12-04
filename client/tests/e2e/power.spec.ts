// Changing a parameter of an off scene keeps it off: the PATCH carries the parameter only, never
// `power`, and the card stays off (number box unfilled, scales in greys). Only power switches a scene on.
import type { SceneConfig } from '../../src/core/types.ts';
import { assert, assertEquals } from '../support/assert.ts';
import { eachPanel } from '../support/fixtures.ts';
import type { Panel } from '../support/panel.ts';

const card = (id: string) => `document.querySelector('.scene-card[data-scene="${id}"]')`;
const isOn = (page: Panel, id: string) =>
  page.evaluate<boolean>(
    `${card(id)}.querySelector('.power').getAttribute('aria-pressed') === 'true'`,
  );
const isOffCard = (page: Panel, id: string) =>
  page.evaluate<boolean>(`${card(id)}.classList.contains('is-off')`);

async function checkOffScene(page: Panel, scene: SceneConfig): Promise<void> {
  const name = `${page.width}px ${scene.id}`;
  if (await isOn(page, scene.id)) {
    const before = page.patches.length;
    await page.evaluate(`${card(scene.id)}.querySelector('.power').click()`);
    await page.waitForPatches(before + 1);
    assertEquals(page.patches.at(-1)!.patch, { power: false }, `${name}: switched off`);
  }
  assert(
    !(await isOn(page, scene.id)) && (await isOffCard(page, scene.id)),
    `${name}: off before the change`,
  );

  // Shift+Right on BRIGHTNESS: one MIDI position, the patch carries part 1's brightness only.
  let before = page.patches.length;
  await page.evaluate(`${card(scene.id)}.querySelector('input[data-field=brightness]').focus()`);
  await page.press('Shift+ArrowRight');
  await page.waitForPatches(before + 1);
  const { parts, ...rest } = page.patches.at(-1)!.patch as { parts?: Record<string, object> };
  assertEquals(Object.keys(rest), [], `${name}: brightness patch`);
  assertEquals(Object.keys(parts?.['1'] ?? {}), ['brightness'], `${name}: brightness patch`);
  assert(
    !(await isOn(page, scene.id)) && (await isOffCard(page, scene.id)),
    `${name}: still off after brightness`,
  );

  if (scene.kind !== 'strip') return;
  // EFFECT into a non-null zone (RAINBOW, positions 52–76): the patch carries the effect only.
  before = page.patches.length;
  await page.evaluate(`(() => { const input = ${card(scene.id)}.querySelector('input[data-field=effect]');
    input.value = "64"; input.dispatchEvent(new Event("input", { bubbles: true })); })()`);
  await page.waitForPatches(before + 1);
  assertEquals(
    page.patches.at(-1)!.patch,
    { parts: { 1: { effect: 'rainbow' } } },
    `${name}: effect patch`,
  );
  assert(
    !(await isOn(page, scene.id)) && (await isOffCard(page, scene.id)),
    `${name}: still off after effect`,
  );
}

eachPanel(
  'off scenes: changing a parameter or the effect does not switch the scene on',
  [1493],
  [1],
  async (page) => {
    const { scenes } = await page.setupConfig();
    for (const kind of ['strip', 'zigbee'])
      await checkOffScene(
        page,
        scenes.find((scene) => scene.kind === kind)!,
      );
  },
);
