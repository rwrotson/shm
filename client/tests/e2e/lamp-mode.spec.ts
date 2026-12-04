// LAMP mode: L turns it on in a Zigbee scene and focuses MASK, whose cursor picks the lamp that
// HUE, SATURATION and BRIGHTNESS then edit; the PATCH carries the whole `lamps` map. Delete resets
// the lamp under the cursor, Esc leaves the mode, the LAMP label toggles it with the pointer.
import { assert, assertEquals } from '../support/assert.ts';
import { eachPanel } from '../support/fixtures.ts';
import type { Panel } from '../support/panel.ts';

const card = (id: string) => `document.querySelector('.scene-card[data-scene="${id}"]')`;
const inMode = (page: Panel, id: string) =>
  page.evaluate<boolean>(`${card(id)}.classList.contains('is-lamp-mode')`);
const target = (page: Panel, id: string) =>
  page.evaluate<string>(`${card(id)}.querySelector('.lamp-target').textContent`);
const focused = (page: Panel) =>
  page.evaluate<string>(
    `(e => e ? e.closest('.scene-card')?.dataset.scene + ':' + (e.dataset.field ?? e.dataset.key) : '')(document.activeElement)`,
  );

eachPanel('LAMP mode edits the lamp under the MASK cursor', [1440, 390], [1], async (page) => {
  const { id, devices } = (await page.setupConfig()).scenes.find(
    (scene) => scene.kind === 'zigbee',
  )!;
  const before = page.patches.length;
  await page.evaluate(`document.activeElement?.blur?.()`);
  assert(!(await inMode(page, id)), 'scene mode at start');

  await page.press('l');
  assertEquals(await focused(page), `${id}:mask`, 'L focuses MASK');
  assert(await inMode(page, id), 'L turns LAMP mode on');
  assertEquals(await target(page, id), '1', 'the cursor starts on lamp 1');

  // Into lamp 2's zone, then one HUE step: only lamp 2 gets its own hue.
  for (let i = 0; i < 14; i++) await page.press('Shift+ArrowRight');
  assertEquals(await target(page, id), '2', 'the cursor picks lamp 2');
  await page.press('h');
  await page.press('Shift+ArrowRight');
  await page.waitForPatches(before + 1);
  const { patch } = page.patches.at(-1)!;
  assertEquals(Object.keys(patch), ['lamps'], 'a lamp edit sends only the lamp map');
  assertEquals(Object.keys(patch.lamps!), [devices[1]], 'only lamp 2 has its own values');
  const own = patch.lamps as Record<string, object>;
  assertEquals(Object.keys(own[devices[1]]), ['hue'], 'lamp 2 has its own hue');
  assertEquals(await target(page, id), '2 OWN', 'lamp 2 marked as own');

  // Delete resets lamp 2 to the scene.
  await page.press('Delete');
  await page.waitForPatches(before + 2);
  assertEquals(page.patches.at(-1)!.patch, { lamps: {} }, 'Delete resets the lamp');

  // Esc leaves the mode; HUE edits the scene again.
  await page.press('Escape');
  assert(!(await inMode(page, id)), 'Esc leaves LAMP mode');
  await page.press('Shift+ArrowRight');
  await page.waitForPatches(before + 3);
  const { parts, ...rest } = page.patches.at(-1)!.patch as { parts?: Record<string, object> };
  assertEquals(Object.keys(rest), [], 'HUE edits the scene');
  assertEquals(Object.keys(parts?.['1'] ?? {}), ['hue'], 'HUE edits part 1');

  // The LAMP label toggles the mode with the pointer.
  await page.evaluate(`${card(id)}.querySelector('button.lamp-mode').click()`);
  assert(await inMode(page, id), 'the LAMP label turns the mode on');
  await page.evaluate(`${card(id)}.querySelector('button.lamp-mode').click()`);
  assert(!(await inMode(page, id)), 'the LAMP label turns the mode off');
});
