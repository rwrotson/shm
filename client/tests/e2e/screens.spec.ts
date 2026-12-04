// Scene screens behind the card tabs, driven by clicks and real key events against the harness's
// library endpoints: SAVE (with overwrite confirmation), LOAD, TIME (editor) and CONF (disabled lamps).
import { expect } from '@playwright/test';
import { assert, assertEquals } from '../support/assert.ts';
import { eachPanel, test } from '../support/fixtures.ts';
import type { Panel } from '../support/panel.ts';

const inCard = (id: string, selector: string) =>
  `document.querySelector('.scene-card[data-scene="${id}"] ${selector}')`;
const click = (page: Panel, id: string, selector: string) =>
  page.evaluate(`${inCard(id, selector)}.click()`);
const text = (page: Panel, id: string, selector: string) =>
  page.evaluate<string>(`${inCard(id, selector)}?.textContent ?? null`);
const active = (page: Panel, id: string) =>
  page.evaluate<string>(`${inCard(id, '.screen.is-active')}.dataset.screen`);
const height = (page: Panel, id: string) =>
  page.evaluate<number>(
    `document.querySelector('.scene-card[data-scene="${id}"]').getBoundingClientRect().height`,
  );

async function checkScreens(page: Panel): Promise<void> {
  const config = await page.setupConfig();
  const strip = config.scenes.find((scene) => scene.kind === 'strip')!.id;
  const zigbee = config.scenes.find((scene) => scene.kind === 'zigbee')!;
  let requests = page.requests.length;

  // Tabs switch the window; the card keeps its height.
  const before = await height(page, strip);
  await click(page, strip, '.scene-tab[data-screen="save"]');
  assertEquals(await active(page, strip), 'save', 'SAVE tab');
  assertEquals(await height(page, strip), before, 'card height on SAVE');

  // SAVE: an empty slot saves at once with the typed name.
  await page.evaluate(
    `(() => { const input = ${inCard(strip, '.name-input')}; input.value = "eve"; input.dispatchEvent(new Event("input", { bubbles: true })); })()`,
  );
  await click(page, strip, '[data-action="save"][data-slot="2"]');
  await page.waitForRequests(++requests);
  assertEquals(
    page.requests.at(-1),
    { method: 'PUT', path: `/${strip}/presets/2`, body: { name: 'EVE' } },
    'save request',
  );
  assertEquals(
    await text(page, strip, '[data-slot="2"][data-action="save"] .row-name'),
    'EVE',
    'saved slot name',
  );

  // A filled slot asks first: the first press only arms it.
  await click(page, strip, '[data-action="save"][data-slot="2"]');
  await page.frame();
  assertEquals(page.requests.length, requests, 'no request on the first press');
  assertEquals(
    await text(page, strip, '[data-slot="2"][data-action="save"] .row-name'),
    'OVERWRITE?',
    'armed slot',
  );
  await click(page, strip, '[data-action="save"][data-slot="2"]');
  await page.waitForRequests(++requests);
  assertEquals(page.requests.at(-1)!.method, 'PUT', 'overwrite on the second press');

  // LOAD: empty slots are disabled; loading marks the slot.
  await click(page, strip, '.scene-tab[data-screen="load"]');
  assert(
    await page.evaluate<boolean>(
      `${inCard(strip, '[data-action="load"][data-slot="1"]')}.disabled`,
    ),
    'empty slot is disabled',
  );
  await click(page, strip, '[data-action="load"][data-slot="2"]');
  await page.waitForRequests(++requests);
  assertEquals(
    page.requests.at(-1),
    { method: 'POST', path: `/${strip}/presets/2/load`, body: undefined },
    'load request',
  );
  assert(
    await page.evaluate<boolean>(
      `${inCard(strip, '[data-action="load"][data-slot="2"]')}.classList.contains("is-loaded")`,
    ),
    'loaded slot is marked',
  );

  // TIME: a new entry through the editor; Shift+→ moves HOUR from 07 to 10.
  await click(page, strip, '.scene-tab[data-screen="time"]');
  await click(page, strip, '[data-action="add"]');
  assertEquals(
    await page.evaluate<string>(`document.activeElement.dataset.key`),
    'field:hour',
    'editor focuses HOUR',
  );
  for (let i = 0; i < 3; i++) await page.press('Shift+ArrowRight');
  assertEquals(await text(page, strip, '[data-value="hour"]'), '10', 'HOUR readout');
  await click(page, strip, '[data-action="day"][data-day="6"]');
  await click(page, strip, '[data-action="store"]');
  await page.waitForRequests(requests + 1);
  assertEquals(
    page.requests.at(-1),
    {
      method: 'POST',
      path: `/${strip}/schedule`,
      body: { time: '10:00', days: [0, 1, 2, 3, 4, 5], action: { preset: 1 }, enabled: true },
    },
    'schedule request',
  );
  assertEquals(await text(page, strip, '.entry-row .row-time'), '10:00', 'entry listed');

  // Esc leaves a screen for CTRL and focuses its tab.
  await page.evaluate(`${inCard(strip, '.entry-row')}.focus()`);
  await page.press('Escape');
  assertEquals(await active(page, strip), 'ctrl', 'Esc returns to CTRL');
  assertEquals(
    await page.evaluate<string>(`document.activeElement.dataset.key`),
    'tab:ctrl',
    'Esc focuses the CTRL tab',
  );

  // CONF: disabling lamp 2 sends a patch; MASK no longer lists it and draws its zone as disabled.
  const patches = page.patches.length;
  await click(page, zigbee.id, '.scene-tab[data-screen="conf"]');
  await click(page, zigbee.id, `[data-action="device"][data-device="${zigbee.devices[1]}"]`);
  for (let attempt = 0; attempt < 100 && page.patches.length === patches; attempt++)
    await new Promise((r) => setTimeout(r, 20));
  assertEquals(
    page.patches.at(-1),
    { zone: zigbee.id, patch: { disabled: [zigbee.devices[1]] } },
    'disable request',
  );
  assertEquals(
    await page.evaluate<string>(
      `${inCard(zigbee.id, `[data-action="device"][data-device="${zigbee.devices[1]}"]`)}.getAttribute('aria-pressed')`,
    ),
    'false',
    'lamp shown off',
  );
  assert(
    !(await text(page, zigbee.id, '[data-value="mask"]')).split('·').includes('2'),
    'MASK readout skips the disabled lamp',
  );
  assert(
    (
      await page.evaluate<string>(
        `${inCard(zigbee.id, '.slider-mask')}.style.getPropertyValue("--mask-fill")`,
      )
    ).includes('#1d1c1a'),
    'MASK draws the disabled zone',
  );
  await click(page, zigbee.id, `[data-action="device"][data-device="${zigbee.devices[1]}"]`);
  await click(page, zigbee.id, '.scene-tab[data-screen="ctrl"]');
}

eachPanel(
  'scene screens: SAVE, LOAD, TIME and CONF through the library API',
  [1440],
  [1],
  checkScreens,
);

for (const { scenario, nextName, switchAway, status } of [
  { scenario: 'clears the submitted name', status: 200 },
  { scenario: 'clears the submitted name while LOAD is open', switchAway: true, status: 200 },
  { scenario: 'keeps a newer name across tabs', nextName: 'next', switchAway: true, status: 200 },
  { scenario: 'keeps a retyped name', nextName: 'eve', status: 200 },
  { scenario: 'keeps the submitted name on failure', status: 500 },
]) {
  test(`SAVE ${scenario} after a delayed response`, async ({ panel, page }) => {
    const strip = (await panel.setupConfig()).scenes.find((scene) => scene.kind === 'strip')!.id;
    const card = page.locator(`.scene-card[data-scene="${strip}"]`);
    const saveTab = card.locator('.scene-tab[data-screen="save"]');
    const loadTab = card.locator('.scene-tab[data-screen="load"]');
    const name = card.locator('.name-input');
    const slot = card.locator('[data-action="save"][data-slot="1"]');
    const delayedSave = Promise.withResolvers<void>();
    const presetUrl = `**/api/zones/${strip}/presets/1`;
    await page.route(presetUrl, async (route) => {
      await delayedSave.promise;
      if (status === 500) await route.fulfill({ status, body: 'Preset write failed' });
      else await route.continue();
    });

    await saveTab.click();
    await name.fill('eve');
    const pending = page.waitForRequest(presetUrl);
    await slot.click();
    expect((await pending).postData()).toBe('{"name":"EVE"}');
    await expect(name).toHaveValue('eve');
    if (nextName !== undefined) {
      await name.clear();
      await name.fill(nextName);
    }
    if (switchAway) await loadTab.click();

    const reload = page.waitForResponse('**/api/state');
    delayedSave.resolve();
    await (await reload).finished();
    await panel.frame();
    const expectedName = nextName ?? (status === 200 ? '' : 'eve');
    await expect(name).toHaveValue(expectedName);
    if (switchAway)
      await expect(card.locator('.screen.is-active')).toHaveAttribute('data-screen', 'load');
    else await loadTab.click();
    await saveTab.click();
    await expect(name).toHaveValue(expectedName);
    await expect(slot.locator('.row-name')).toHaveText(status === 200 ? 'EVE' : 'EMPTY');
  });
}

test('TIME releases resize observations on closing the editor', async ({ panel }) => {
  const { page } = panel;
  const strip = (await panel.setupConfig()).scenes.find((scene) => scene.kind === 'strip')!.id;
  const card = page.locator(`.scene-card[data-scene="${strip}"]`);
  const add = card.locator('[data-action="add"]');
  const back = card.locator('[data-action="back"]');
  await card.locator('.scene-tab[data-screen="time"]').click();

  const count = await page.evaluateHandle(() => {
    const targets = new Set<Element>();
    // eslint-disable-next-line @typescript-eslint/unbound-method -- The wrappers call both methods with the observer instance.
    const { observe, unobserve } = ResizeObserver.prototype;
    ResizeObserver.prototype.observe = function (target, options) {
      observe.call(this, target, options);
      if (target.closest('.time-editor')) targets.add(target);
    };
    ResizeObserver.prototype.unobserve = function (target) {
      unobserve.call(this, target);
      targets.delete(target);
    };
    return () => targets.size;
  });
  const baseline = await count.evaluate((observed) => observed());

  for (let cycle = 0; cycle < 3; cycle++) {
    await add.click();
    expect(await count.evaluate((observed) => observed())).toBe(baseline + 3);
    await back.click();
    expect(await count.evaluate((observed) => observed())).toBe(baseline);
  }
});

test('TIME allows one pending write per draft and keeps newer drafts open', async ({ panel }) => {
  const { page } = panel;
  const strip = (await panel.setupConfig()).scenes.find((scene) => scene.kind === 'strip')!.id;
  const card = page.locator(`.scene-card[data-scene="${strip}"]`);
  const action = (name: string) => card.locator(`[data-action="${name}"]`);
  const save = action('store');
  const del = action('remove');
  const hour = card.locator('[data-value="hour"]');

  await card.locator('.scene-tab[data-screen="time"]').click();
  await action('add').click();
  await save.click();
  await action('edit').click();
  await panel.press('Shift+ArrowRight');

  const failedSave = Promise.withResolvers<void>();
  const delayedDelete = Promise.withResolvers<void>();
  const methods: string[] = [];
  const entryUrl = `**/api/zones/${strip}/schedule/*`;
  await page.route(entryUrl, async (route) => {
    const method = route.request().method();
    methods.push(method);
    if (methods.length === 1) {
      await failedSave.promise;
      await route.fulfill({ status: 500, body: 'Schedule write failed' });
    } else {
      if (method === 'DELETE') await delayedDelete.promise;
      await route.continue();
    }
  });

  await save.click();
  await expect.poll(() => methods).toEqual(['PUT']);
  await expect(save).toBeDisabled();
  await expect(del).toBeDisabled();
  await expect(card.locator('.time-editor input:disabled')).toHaveCount(3);
  await expect(card.locator('.day-toggle:disabled')).toHaveCount(7);
  await expect(action('enabled')).toBeDisabled();
  await expect(action('back')).toBeEnabled();
  await click(panel, strip, '[data-action="store"]');
  await click(panel, strip, '[data-action="remove"]');
  await panel.frame();
  expect(methods).toEqual(['PUT']);

  failedSave.resolve();
  await expect(save).toBeEnabled();
  await expect(del).toBeEnabled();
  await expect(card.locator('.time-editor input:enabled')).toHaveCount(3);
  await expect(card.locator('.day-toggle:enabled')).toHaveCount(7);
  await expect(action('enabled')).toBeEnabled();
  await expect(hour).toHaveText('08');
  await save.click();
  await expect(action('edit')).toContainText('08:00');
  await action('edit').click();

  await del.click();
  await expect.poll(() => methods).toEqual(['PUT', 'PUT', 'DELETE']);
  await expect(del).toBeDisabled();
  await expect(save).toBeDisabled();
  await click(panel, strip, '[data-action="remove"]');
  await click(panel, strip, '[data-action="store"]');
  await action('back').click();
  await action('edit').click();
  await panel.press('Shift+ArrowRight');
  await expect(save).toBeEnabled();

  const reload = page.waitForResponse('**/api/state');
  delayedDelete.resolve();
  await (await reload).finished();
  await panel.frame();
  await expect(hour).toHaveText('09');
  await expect(save).toBeEnabled();
  expect(methods).toEqual(['PUT', 'PUT', 'DELETE']);
  await action('back').click();
  await expect(action('edit')).toHaveCount(0);
});
