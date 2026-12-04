// CONF edits the setup through PATCH /api/setup/scenes/{id}: rename, add a free lamp from the picker
// (waiting while the bridge answers 503), move a lamp with Shift+↓ and delete it after DELETE?. The
// panel shows nothing locally: it redraws from the rebuilt config and keeps CONF open.
import { expect } from '@playwright/test';
import { test } from '../support/fixtures.ts';

test.use({ viewport: { width: 1440, height: 1000 } });

test('CONF: rename, add, move and remove a lamp', async ({ panel, page, api }) => {
  const zigbee = (await panel.setupConfig()).scenes.find((scene) => scene.kind === 'zigbee')!;
  const [first, second] = zigbee.devices;
  const card = page.locator(`.scene-card[data-scene="${zigbee.id}"]`);
  const names = () => card.locator('.screen-conf [data-action="device"] .row-name');
  const height = () => card.evaluate((element) => element.getBoundingClientRect().height);
  const before = await height();
  await card.locator('.scene-tab[data-screen="conf"]').click();

  // Rename on Enter.
  const name = card.locator('[data-action="rename"]');
  await expect(name).toHaveValue(zigbee.name);
  await name.fill('Hall');
  await name.press('Enter');
  await expect.poll(() => api.setupRequests.length).toBe(1);
  expect(api.setupRequests[0]?.body).toEqual({ name: 'Hall' });
  await expect(card.locator('h2')).toHaveText('HALL');
  await expect(card.locator('.screen.is-active')).toHaveAttribute('data-screen', 'conf');

  // Add a free lamp: the picker waits out the 503 and lists only free lamps with their model.
  api.unavailable.count = 1;
  await card.locator('[data-action="add"]').click();
  await expect(card.locator('.screen-hint')).toHaveText('LOADING...');
  const pick = card.locator('[data-action="pick"]');
  await expect(pick).toHaveCount(2);
  await expect(pick.first()).toContainText('FREE_1');
  await expect(pick.first()).toContainText('TEST BULB');
  // Esc closes the picker, not CONF.
  await page.keyboard.press('Escape');
  await expect(pick).toHaveCount(0);
  await expect(card.locator('.screen.is-active')).toHaveAttribute('data-screen', 'conf');
  await card.locator('[data-action="add"]').click();
  await pick.first().click();
  await expect.poll(() => api.setupRequests.length).toBe(2);
  expect(api.setupRequests[1]?.body).toEqual({ lamps: [...zigbee.devices, 'free_1'] });
  await expect(names()).toHaveCount(zigbee.devices.length + 1);
  await expect(names().last()).toHaveText('FREE_1');

  // Move the first lamp down with Shift+↓: the focus stays on it.
  await card.locator(`[data-key="device:${first}"]`).focus();
  await page.keyboard.press('Shift+ArrowDown');
  await expect.poll(() => api.setupRequests.length).toBe(3);
  expect((api.setupRequests[2]?.body as { lamps: string[] }).lamps.slice(0, 2)).toEqual([
    second,
    first,
  ]);
  await expect(names().nth(1)).toHaveText(first.toUpperCase());
  await expect(card.locator(`[data-key="device:${first}"]`)).toBeFocused();

  // DEL asks DELETE? first.
  await card.locator(`[data-key="del:${first}"]`).click();
  await expect(card.locator(`[data-key="device:${first}"]`)).toContainText('DELETE?');
  expect(api.setupRequests).toHaveLength(3);
  await card.locator(`[data-key="del:${first}"]`).click();
  await expect.poll(() => api.setupRequests.length).toBe(4);
  await expect(names()).toHaveCount(zigbee.devices.length);
  expect(api.devices.find((device) => device.name === first)?.scene).toBeNull();

  // CONF scrolls inside the cell: the card keeps its height.
  expect(await height()).toBe(before);
});

test('CONF: back-to-back edits queue and the panel follows the rebuilt setup', async ({
  panel,
  page,
  api,
}) => {
  const zigbee = (await panel.setupConfig()).scenes.find((scene) => scene.kind === 'zigbee')!;
  const card = page.locator(`.scene-card[data-scene="${zigbee.id}"]`);
  await card.locator('.scene-tab[data-screen="conf"]').click();
  const name = card.locator('[data-action="rename"]');
  await name.fill('One');
  await name.press('Enter');
  await name.fill('Two');
  await name.press('Enter');
  await expect(card.locator('h2')).toHaveText('TWO');
  expect(api.setupRequests.map(({ body }) => body)).toEqual([{ name: 'One' }, { name: 'Two' }]);
});

test('CONF Strip: LED count, +STRIP, LIMIT and PSU', async ({ panel, page, api }) => {
  const strip = (await panel.setupConfig()).scenes.find((scene) => scene.kind === 'strip')!;
  const card = page.locator(`.scene-card[data-scene="${strip.id}"]`);
  await card.locator('.scene-tab[data-screen="conf"]').click();
  const leds = card.locator('[data-action="leds"]').first();
  await leds.fill('100');
  await leds.press('Enter');
  await expect.poll(() => api.setupRequests.length).toBe(1);
  expect(api.setupRequests[0]?.body).toMatchObject({ strips: [{ leds: 100 }] });
  await card.locator('[data-action="add"]').click();
  await expect.poll(() => api.setupRequests.length).toBe(2);
  await expect(card.locator('[data-action="leds"]')).toHaveCount(2);
  const limit = card.locator('[data-action="limit"]');
  await limit.fill('5000');
  await limit.press('Enter');
  await expect.poll(() => api.setupRequests.length).toBe(3);
  expect(api.setupRequests[2]?.body).toEqual({ current_limit_ma: 5000 });
  await card.locator('[data-action="psu"]').click();
  await expect.poll(() => api.setupRequests.length).toBe(4);
  expect(api.setupRequests[3]?.body).toEqual({ psu: false });
  await expect(card.locator('[data-action="psu"] .row-value')).toHaveText('OFF');
});

test('CONF: a long lamp list scrolls inside the cell', async ({ panel, page, api }) => {
  const zigbee = (await panel.setupConfig()).scenes.find((scene) => scene.kind === 'zigbee')!;
  const card = page.locator(`.scene-card[data-scene="${zigbee.id}"]`);
  const before = await card.evaluate((element) => element.getBoundingClientRect().height);
  for (let i = 0; i < 9; i++)
    api.devices.push({ name: `extra_${String(i)}`, ieee: null, model: null, scene: null });
  await card.locator('.scene-tab[data-screen="conf"]').click();
  for (let i = 0; i < 9; i++) {
    await card.locator('[data-action="add"]').click();
    await card.locator(`[data-device="extra_${String(i)}"]`).click();
    await expect.poll(() => api.setupRequests.length).toBe(i + 1);
    await expect(card.locator('[data-action="device"]')).toHaveCount(zigbee.devices.length + i + 1);
  }
  const screen = card.locator('.screen-conf');
  expect(await screen.evaluate((element) => element.scrollHeight > element.clientHeight)).toBe(
    true,
  );
  expect(await card.evaluate((element) => element.getBoundingClientRect().height)).toBe(before);
  // Focusing the last row scrolls it into view.
  await card.locator('[data-key="device:extra_8"]').focus();
  expect(await screen.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
});

test('CONF: a scene whose lamps were all removed keeps its card', async ({ panel, page, api }) => {
  const zigbee = (await panel.setupConfig()).scenes.find((scene) => scene.kind === 'zigbee')!;
  const card = page.locator(`.scene-card[data-scene="${zigbee.id}"]`);
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await card.locator('.scene-tab[data-screen="conf"]').click();
  for (let left = zigbee.devices.length; left > 0; left--) {
    const del = card.locator('[data-action="remove"]').first();
    await del.click();
    await del.click();
    await expect(card.locator('[data-action="device"]')).toHaveCount(left - 1);
  }
  expect(api.setupRequests).toHaveLength(zigbee.devices.length);
  await expect(card.locator('[data-action="add"]')).toBeVisible();
  await card.locator('.scene-tab[data-screen="ctrl"]').click();
  await expect(card.locator('.power')).toBeVisible();
  expect(errors).toEqual([]);
});

test('CONF: the part cell splits a scene into CTRL columns and merges it back', async ({
  panel,
  page,
  api,
}) => {
  const zigbee = (await panel.setupConfig()).scenes.find((scene) => scene.kind === 'zigbee')!;
  const [first, second] = zigbee.devices;
  expect(zigbee.subscenes).toHaveLength(1);
  const card = page.locator(`.scene-card[data-scene="${zigbee.id}"]`);
  const height = () => card.evaluate((element) => element.getBoundingClientRect().height);
  const before = await height();
  await card.locator('.scene-tab[data-screen="conf"]').click();
  const cell = (device: string) => card.locator(`[data-key="part:${device}"]`);
  await expect(cell(first)).toHaveText('P1');

  // Click: the lamp opens part 2 and CTRL shows two columns.
  await cell(second).click();
  await expect.poll(() => api.setupRequests.length).toBe(1);
  const parts = (api.setupRequests[0]?.body as { subscenes: string[][] }).subscenes;
  expect(parts).toEqual([zigbee.devices.filter((device) => device !== second), [second]]);
  await expect(cell(second)).toHaveText('P2');
  await expect(card.locator('.screen.is-active')).toHaveAttribute('data-screen', 'conf');
  expect(await height()).toBe(before);
  await card.locator('.scene-tab[data-screen="ctrl"]').click();
  await expect(card.locator('.slider-hue')).toHaveCount(2);

  // Keyboard: P on the focused row. A second lamp joins P2, then opens P3 (three columns).
  const third = zigbee.devices[2];
  const press = async (device: string, requests: number, label: string) => {
    await cell(device).focus();
    await page.keyboard.press('p');
    await expect.poll(() => api.setupRequests.length).toBe(requests);
    await expect(cell(device)).toHaveText(label);
  };
  await card.locator('.scene-tab[data-screen="conf"]').click();
  await press(third, 2, 'P2');
  await press(third, 3, 'P3');
  await card.locator('.scene-tab[data-screen="ctrl"]').click();
  await expect(card.locator('.slider-hue')).toHaveCount(3);

  // P3 wraps to P1; the last lamp alone in its part goes back to part 1, so the columns merge.
  await card.locator('.scene-tab[data-screen="conf"]').click();
  await press(third, 4, 'P1');
  await press(second, 5, 'P1');
  await card.locator('.scene-tab[data-screen="ctrl"]').click();
  await expect(card.locator('.slider-hue')).toHaveCount(1);
});
