// NEW, DELETE SCENE and the column order: the draft card (client only until CREATE), POST, DELETE and PUT
// /api/setup/*, and the panel following the rebuild with the new scene's CONF open.
import { expect, type Page } from '@playwright/test';
import { test } from '../support/fixtures.ts';

test.use({ viewport: { width: 1493, height: 1000 } });

// Every test starts with the panel open.
test.beforeEach(async ({ panel }) => {
  await panel.frame();
});

const cards = (page: Page) => page.locator('.scene-card[data-scene]');

test('NEW opens a draft card that CANCEL and Esc close without a request', async ({
  page,
  api,
}) => {
  const draft = page.locator('.scene-draft');
  await page.locator('#new-scene').click();
  await expect(draft).toBeVisible();
  await expect(draft.locator('.name-input')).toBeFocused();
  // The draft is the last card of the grid.
  await expect(page.locator('#scenes > :last-child')).toHaveClass(/scene-draft/);
  await draft.locator('[data-action="cancel"]').click();
  await expect(draft).toHaveCount(0);
  // N opens it again and Esc cancels it.
  await page.keyboard.press('n');
  await expect(draft.locator('.name-input')).toBeFocused();
  await page.keyboard.type('nope');
  await expect(draft.locator('.name-input')).toHaveValue('nope');
  await page.keyboard.press('Escape');
  await expect(draft).toHaveCount(0);
  expect(api.setupRequests).toEqual([]);
  // KEYS lists N.
  await page.locator('#keymap summary').click();
  await expect(page.locator('#keymap dd', { hasText: 'NEW SCENE' })).toBeVisible();
});

test('CREATE adds a Zigbee scene and opens its CONF', async ({ page, api }) => {
  await page.locator('#new-scene').click();
  const draft = page.locator('.scene-draft');
  await draft.locator('.name-input').fill('Hall lights');
  await draft.locator('.name-input').press('Enter');
  await expect.poll(() => api.setupRequests.length).toBe(1);
  expect(api.setupRequests[0]).toMatchObject({
    method: 'POST',
    path: '/api/setup/scenes',
    body: { name: 'Hall lights', kind: 'zigbee' },
  });
  await expect(cards(page)).toHaveCount(6);
  await expect(draft).toHaveCount(0);
  const card = page.locator('.scene-card[data-scene="hall_lights"]');
  await expect(card.locator('.screen.is-active')).toHaveAttribute('data-screen', 'conf');
  await expect(card.locator('.scene-tab[data-screen="conf"]')).toBeFocused();
  await expect(card.locator('h2')).toHaveText('HALL LIGHTS');
  await expect(card.locator('[data-action="add"]')).toBeVisible();
});

test('CREATE with the STRIP kind adds a strip scene', async ({ page, api }) => {
  await page.locator('#new-scene').click();
  const draft = page.locator('.scene-draft');
  await expect(draft.locator('[data-kind="zigbee"]')).toHaveAttribute('aria-pressed', 'true');
  await draft.locator('.name-input').fill('Shelf');
  await draft.locator('[data-kind="strip"]').click();
  await expect(draft.locator('[data-kind="strip"]')).toHaveAttribute('aria-pressed', 'true');
  await draft.locator('[data-action="create"]').click();
  await expect.poll(() => api.setupRequests.length).toBe(1);
  expect(api.setupRequests[0]?.body).toEqual({ name: 'Shelf', kind: 'strip' });
  const card = page.locator('.scene-card[data-scene="shelf"]');
  await expect(card.locator('[data-action="leds"]')).toHaveCount(0);
  await expect(card.locator('[data-action="psu"]')).toBeVisible();
  await expect(card.locator('[data-action="limit"]')).toBeVisible();
});

test('< from the draft buttons enters the last scene and > stays', async ({ page }) => {
  await page.locator('#new-scene').click();
  const draft = page.locator('.scene-draft');
  const kind = draft.locator('[data-kind="strip"]');
  await kind.focus();
  await page.keyboard.press('ArrowRight');
  await expect(kind).toBeFocused();
  await page.keyboard.press('ArrowLeft');
  await expect(cards(page).last().locator(':focus')).toHaveCount(1);
  await expect(draft.locator(':focus')).toHaveCount(0);
});

test('CREATE needs a name', async ({ page, api }) => {
  await page.locator('#new-scene').click();
  const draft = page.locator('.scene-draft');
  await draft.locator('[data-action="create"]').click();
  await expect(page.locator('#toast')).toContainText('NAME THE SCENE');
  await expect(draft.locator('.name-input')).toBeFocused();
  expect(api.setupRequests).toEqual([]);
});

test('DELETE SCENE asks DELETE? and removes the column', async ({ panel, page, api }) => {
  const [first] = (await panel.setupConfig()).scenes;
  const card = page.locator(`.scene-card[data-scene="${first.id}"]`);
  await card.locator('.scene-tab[data-screen="conf"]').click();
  const remove = card.locator('[data-action="scene-delete"]');
  await remove.click();
  await expect(remove).toContainText('DELETE?');
  expect(api.setupRequests).toEqual([]);
  await remove.click();
  await expect.poll(() => api.setupRequests.length).toBe(1);
  expect(api.setupRequests[0]).toMatchObject({
    method: 'DELETE',
    path: `/api/setup/scenes/${first.id}`,
  });
  await expect(cards(page)).toHaveCount(4);
  await expect(card).toHaveCount(0);
});

test('< > move the column and keep CONF open on the moved scene', async ({ panel, page, api }) => {
  const ids = (await panel.setupConfig()).scenes.map((scene) => scene.id);
  const card = page.locator(`.scene-card[data-scene="${ids[0]}"]`);
  await card.locator('.scene-tab[data-screen="conf"]').click();
  await expect(card.locator('[data-action="scene-left"]')).toBeDisabled();
  await card.locator('[data-action="scene-right"]').focus();
  await page.keyboard.press('Enter');
  await expect.poll(() => api.setupRequests.length).toBe(1);
  expect(api.setupRequests[0]).toMatchObject({
    method: 'PUT',
    path: '/api/setup/order',
    body: { ids: [ids[1], ids[0], ...ids.slice(2)] },
  });
  await expect(cards(page).nth(1)).toHaveAttribute('data-scene', ids[0]);
  await expect(card.locator('.screen.is-active')).toHaveAttribute('data-screen', 'conf');
  await expect(card.locator('[data-action="scene-right"]')).toBeFocused();
  await expect(card.locator('.row-value', { hasText: '2/5' })).toBeVisible();
  await card.locator('[data-action="scene-left"]').click();
  await expect(cards(page).first()).toHaveAttribute('data-scene', ids[0]);
});

test('NEW is disabled at nine scenes', async ({ page }) => {
  const button = page.locator('#new-scene');
  for (let n = 6; n <= 9; n++) {
    await expect(button).toBeEnabled();
    await button.click();
    await page.locator('.scene-draft .name-input').fill(`Scene ${String(n)}`);
    await page.keyboard.press('Enter');
    await expect(cards(page)).toHaveCount(n);
  }
  await expect(button).toBeDisabled();
  await page.keyboard.press('n');
  await expect(page.locator('.scene-draft')).toHaveCount(0);
});

test('taking every strip scene off the PSU keeps the PSU and its CONF row', async ({
  panel,
  page,
}) => {
  const config = await panel.setupConfig();
  const strips = config.scenes.filter((scene) => scene.kind === 'strip');
  for (const strip of strips) {
    const card = page.locator(`.scene-card[data-scene="${strip.id}"]`);
    await card.locator('.scene-tab[data-screen="conf"]').click();
    await card.locator('[data-action="psu"]').click();
    await expect(card.locator('[data-action="psu"] .row-value')).toHaveText('OFF');
  }
  await expect(page.locator('#psu')).toBeVisible();
  await expect(page.locator('#psu .psu-total')).toHaveText('EST 0.00 A');
  await expect(page.locator('#psu .psu-split')).toHaveText('NO SCENES');
  const first = page.locator(`.scene-card[data-scene="${strips[0].id}"]`);
  await first.locator('[data-action="psu"]').click();
  await expect(first.locator('[data-action="psu"] .row-value')).toHaveText('ON');
});
