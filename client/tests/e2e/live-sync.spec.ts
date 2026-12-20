import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

import { expect, test as base, type Locator, type WebSocketRoute } from '@playwright/test';

import type { components } from '../../src/core/generated/schema.js';
import type { StateMessage } from '../../src/core/types.ts';

const serverRoot = fileURLToPath(new URL('../../../server/', import.meta.url));
const fixture = 'tests/fixtures/setup.toml';

const test = base.extend<{
  demo: { url: string; restart(config?: string): Promise<void> };
  demoUrl: string;
}>({
  demo: async ({ request }, use) => {
    const data = await mkdtemp(join(tmpdir(), 'shm-e2e-'));
    let stop: (() => Promise<void>) | undefined;
    const start = async (port: string, config: string) => {
      const python = join(serverRoot, '.venv/bin/python');
      const localPython = existsSync(python);
      const args = ['scripts/dev_server.py', '--port', port, '--config', config];
      const process = spawn(
        localPython ? python : 'uv',
        localPython ? args : ['run', '--locked', 'python', ...args],
        {
          cwd: serverRoot,
          env: { ...globalThis.process.env, SHM_DATA: data },
          stdio: ['ignore', 'pipe', 'pipe'],
        },
      );
      let stderr = '';
      process.stderr.setEncoding('utf8').on('data', (chunk: string) => {
        stderr += chunk;
      });
      const lines = createInterface({ input: process.stdout });
      const exited = new Promise<void>((resolve) => process.once('close', () => resolve()));
      stop = async () => {
        lines.close();
        process.kill();
        await exited;
      };
      const url = await new Promise<string>((resolve, reject) => {
        process.on('error', reject);
        process.on('close', () => reject(new Error(`Demo server exited: ${stderr}`)));
        lines.on('line', (line) => {
          const match = /^shm panel \(demo\): (http:\/\/127\.0\.0\.1:\d+\/)$/u.exec(line);
          if (match?.[1]) resolve(match[1]);
        });
      });
      await expect
        .poll(async () => {
          try {
            const response = await request.get(new URL('/api/state', url).href);
            return response.status();
          } catch (error) {
            // The demo prints its address after binding and before Uvicorn starts listening.
            if (error instanceof Error && error.message.includes('ECONNREFUSED')) return undefined;
            throw error;
          }
        })
        .toBe(200);
      return url;
    };
    try {
      const url = await start('0', fixture);
      await use({
        url,
        restart: async (config) => {
          await stop?.();
          const path = config === undefined ? fixture : join(data, 'setup.toml');
          if (config !== undefined) await writeFile(path, config);
          await start(new URL(url).port, path);
        },
      });
    } finally {
      await stop?.();
      await rm(data, { recursive: true, force: true });
    }
  },
  demoUrl: async ({ demo }, use) => use(demo.url),
});

function setBrightness(input: Locator, position: string): Promise<void> {
  return input.evaluate((element: HTMLInputElement, value) => {
    element.value = value;
    element.dispatchEvent(new Event('input', { bubbles: true }));
  }, position);
}

test('startup retries a failed config request while the original socket stays open', async ({
  page,
  demoUrl,
}) => {
  let connections = 0;
  await page.routeWebSocket('**/api/ws', (route) => {
    connections += 1;
    route.connectToServer();
  });
  let configRequests = 0;
  await page.route('**/api/config', (route) => {
    configRequests += 1;
    return configRequests === 1 ? route.fulfill({ status: 503 }) : route.continue();
  });
  await page.goto(demoUrl);
  await expect(page.locator('#toast')).toHaveText('Request failed (503)');
  await expect(page.locator('.scene-card')).toHaveCount(5);
  await expect(page.locator('#connection span:last-child')).toHaveText('CONNECTED');
  expect(configRequests).toBe(2);
  expect(connections).toBe(1);
});

test('CONF shows individual LED counts from the live API', async ({ page, demoUrl }) => {
  const card = page.locator('.scene-card[data-scene="strip_b"]');
  const conf = card.locator('button[data-screen="conf"]');
  const rows = card.locator('.screen-conf .device-row:has([data-action="leds"])');

  await page.goto(demoUrl);
  await conf.click();
  await expect(rows.locator('.row-name')).toHaveText(['STRIP_B_1', 'STRIP_B_2']);
  await expect(rows.nth(0).locator('[data-action="leds"]')).toHaveValue('280');
  await expect(rows.nth(1).locator('[data-action="leds"]')).toHaveValue('320');
});

for (const restart of [false, true]) {
  test(`TIME retries a lost create response${restart ? ' after API restart' : ''}`, async ({
    page,
    request,
    demo,
  }) => {
    const stateUrl = new URL('/api/state', demo.url).href;
    const entries = async () => {
      const state = (await (await request.get(stateUrl)).json()) as StateMessage;
      return state.library.schedule.strip_a ?? [];
    };
    const keys: (string | null)[] = [];
    await page.route('**/api/zones/strip_a/schedule', async (route) => {
      keys.push(await route.request().headerValue('idempotency-key'));
      if (keys.length === 1) {
        expect((await route.fetch()).ok()).toBe(true);
        await route.abort();
      } else {
        await route.continue();
      }
    });

    await page.goto(demo.url);
    const card = page.locator('.scene-card[data-scene="strip_a"]');
    const add = card.locator('[data-action="add"]');
    const save = card.locator('[data-action="store"]');
    const rows = card.locator('.entry-row');
    await card.locator('button[data-screen="time"]').click();
    await add.click();
    await save.click();
    await expect(page.locator('#toast')).toHaveText('Network error reaching the light server');
    await expect(save).toBeEnabled();
    const first = await entries();
    expect(first).toHaveLength(1);
    expect(keys[0]).toMatch(/^[a-f0-9]{32}$/);

    if (restart) {
      const config = page.waitForResponse('**/api/config');
      await demo.restart();
      expect((await config).ok()).toBe(true);
      await expect(page.locator('#connection span:last-child')).toHaveText('CONNECTED');
    }

    await save.click();
    await expect(rows).toHaveCount(1);
    expect(await entries()).toEqual(first);
    expect(keys).toEqual([keys[0], keys[0]]);

    await add.click();
    await save.click();
    await expect(rows).toHaveCount(2);
    expect(keys[2]).toMatch(/^[a-f0-9]{32}$/);
    expect(keys[2]).not.toBe(keys[0]);
    const [existing, independent] = await entries();
    expect(independent.id).not.toBe(existing.id);
    expect(independent).toEqual({ ...existing, id: independent.id });
  });
}

for (const failUpdate of [false, true]) {
  test(`TIME saves a changed draft after losing its create response${failUpdate ? ' and retries a failed update by ID' : ''}`, async ({
    page,
    request,
    demoUrl,
  }) => {
    const stateUrl = new URL('/api/state', demoUrl).href;
    const entries = async () => {
      const state = (await (await request.get(stateUrl)).json()) as StateMessage;
      return state.library.schedule.strip_a ?? [];
    };
    const writes: {
      method: string;
      path: string;
      key: string | null;
      body: components['schemas']['ScheduleEntryInput'];
    }[] = [];
    await page.route(/\/api\/zones\/strip_a\/schedule(?:\/[^/?]+)?$/u, async (route) => {
      const sent = route.request();
      writes.push({
        method: sent.method(),
        path: new URL(sent.url()).pathname,
        key: await sent.headerValue('idempotency-key'),
        body: sent.postDataJSON() as components['schemas']['ScheduleEntryInput'],
      });
      if (writes.length === 1) {
        expect((await route.fetch()).ok()).toBe(true);
        await route.abort();
      } else if (failUpdate && writes.length === 3) {
        await route.fulfill({ status: 500, json: { detail: 'Schedule write failed' } });
      } else {
        await route.continue();
      }
    });

    await page.goto(demoUrl);
    const card = page.locator('.scene-card[data-scene="strip_a"]');
    const save = card.locator('[data-action="store"]');
    const hour = card.locator('input[data-field="hour"]');
    const rows = card.locator('.entry-row');
    await card.locator('button[data-screen="time"]').click();
    await card.locator('[data-action="add"]').click();
    await save.click();
    await expect(page.locator('#toast')).toHaveText('Network error reaching the light server');
    await expect(save).toBeEnabled();
    const first = await entries();
    expect(first).toHaveLength(1);
    expect(first[0].time).toBe('07:00');

    await hour.press('Shift+ArrowRight');
    await expect(hour).toHaveValue('8');
    await save.click();
    if (failUpdate) {
      await expect(page.locator('#toast')).toHaveText('Schedule write failed');
      await expect(card.locator('[data-action="remove"]')).toBeEnabled();
      await expect(hour).toHaveValue('8');
      expect(await entries()).toEqual(first);
      await save.click();
    }

    await expect(rows).toHaveCount(1);
    await expect(rows).toContainText('08:00');
    expect(await entries()).toEqual([{ ...first[0], time: '08:00' }]);
    const { id, ...body } = first[0];
    const create = {
      method: 'POST',
      path: '/api/zones/strip_a/schedule',
      key: writes[0].key,
      body,
    };
    const update = {
      method: 'PUT',
      path: `${create.path}/${id}`,
      key: null,
      body: { ...body, time: '08:00' },
    };
    expect(create.key).toMatch(/^[a-f0-9]{32}$/);
    expect(writes).toEqual(
      failUpdate ? [create, create, update, update] : [create, create, update],
    );
  });
}

for (const lostRejection of [false, true]) {
  test(`TIME saves corrected fields after a create validation error${lostRejection ? ' on replay' : ''}`, async ({
    page,
    demoUrl,
  }) => {
    const writes: { key: string | null; time: string }[] = [];
    await page.route('**/api/zones/strip_a/schedule', async (route) => {
      const sent = route.request();
      const { time } = sent.postDataJSON() as components['schemas']['ScheduleEntryInput'];
      writes.push({ key: await sent.headerValue('idempotency-key'), time });
      if (lostRejection && writes.length === 1) await route.abort();
      else if (writes.length === (lostRejection ? 2 : 1))
        await route.fulfill({ status: 422, json: { detail: 'Invalid time' } });
      else await route.continue();
    });

    await page.goto(demoUrl);
    const card = page.locator('.scene-card[data-scene="strip_a"]');
    const save = card.locator('[data-action="store"]');
    const hour = card.locator('input[data-field="hour"]');
    const toast = page.locator('#toast');
    await card.locator('button[data-screen="time"]').click();
    await card.locator('[data-action="add"]').click();
    await save.click();
    if (lostRejection) {
      await expect(toast).toHaveText('Network error reaching the light server');
      await expect(hour).toBeEnabled();
      await hour.press('Shift+ArrowRight');
      await save.click();
    }
    await expect(toast).toHaveText('Invalid time');
    await expect(hour).toBeEnabled();
    if (!lostRejection) await hour.press('Shift+ArrowRight');
    await save.click();
    const rows = card.locator('.entry-row');
    await expect(rows).toHaveCount(1);
    await expect(rows).toContainText('08:00');
    const corrected = writes.at(-1)!;
    expect(corrected.key).toMatch(/^[a-f0-9]{32}$/);
    expect(corrected.key).not.toBe(writes[0].key);
    const original = { key: writes[0].key, time: '07:00' };
    const final = { key: corrected.key, time: '08:00' };
    expect(writes).toEqual(lostRejection ? [original, original, final] : [original, final]);
  });
}

test('API restarts preserve the same layout and rebuild it when scenes change', async ({
  page,
  demo,
}) => {
  const configStarted = Promise.withResolvers<void>();
  const releaseConfig = Promise.withResolvers<void>();
  const errors: Error[] = [];
  page.on('pageerror', (error) => errors.push(error));
  await page.goto(demo.url);
  const strip = page.locator('.scene-card[data-scene="strip_a"]');
  const tab = strip.locator('button[data-screen="conf"]');
  await tab.click();
  await expect(tab).toHaveAttribute('aria-pressed', 'true');

  const refreshed = page.waitForResponse('**/api/config');
  await demo.restart();
  expect((await refreshed).ok()).toBe(true);
  await expect(page.locator('#connection span:last-child')).toHaveText('CONNECTED');
  await expect(tab).toBeFocused();
  await expect(tab).toHaveAttribute('aria-pressed', 'true');

  await page.route('**/api/config', async (route) => {
    configStarted.resolve();
    await releaseConfig.promise;
    await route.continue();
  });
  const original = await readFile(join(serverRoot, fixture), 'utf8');
  const changed = original
    .replaceAll('zigbee_c', 'zigbee_d')
    .replace('name = "ZB C"', 'name = "ZB D"');
  const removed = page.locator('.scene-card[data-scene="zigbee_c"]');
  const added = page.locator('.scene-card[data-scene="zigbee_d"]');
  try {
    await demo.restart(changed);
    await configStarted.promise;
    await expect(removed).toHaveCount(1);
    await expect(added).toHaveCount(0);
    releaseConfig.resolve();
    await expect(removed).toHaveCount(0);
    await expect(added.locator('h2')).toHaveText('ZB D');
    await expect(page.locator('.scene-card')).toHaveCount(5);
    await expect(page.locator('#connection span:last-child')).toHaveText('CONNECTED');
    const power = added.locator('button.power');
    const patched = page.waitForResponse('**/api/zones/zigbee_d');
    await power.click();
    expect((await patched).ok()).toBe(true);
    await expect(power).toHaveAttribute('aria-pressed', 'true');
    expect(errors).toEqual([]);
  } finally {
    releaseConfig.resolve();
  }
});

for (const method of ['PATCH', 'PUT']) {
  test(`a stale ${method} reaching an unseen restart gets 409 without replay`, async ({
    page,
    request,
    demo,
  }) => {
    const stateUrl = new URL('/api/state', demo.url).href;
    const original = (await (await request.get(stateUrl)).json()) as StateMessage;
    const initialInstance = original.sync.instance_id;
    // Keep an old socket snapshot active while HTTP moves to the new API.
    await page.routeWebSocket('**/api/ws', (socket) => socket.send(JSON.stringify(original)));
    await page.goto(demo.url);
    const card = page.locator('.scene-card[data-scene="strip_a"]');
    await expect(card).toBeVisible();
    const brightness = card.locator('input[data-field="brightness"]');
    const initialBrightness = await brightness.inputValue();
    const path = method === 'PATCH' ? '/api/zones/strip_a' : '/api/zones/strip_a/presets/1';
    const mutationStarted = Promise.withResolvers<string | undefined>();
    const releaseMutation = Promise.withResolvers<void>();
    let attempts = 0;
    await page.route(`**${path}`, async (route) => {
      attempts += 1;
      mutationStarted.resolve(
        (await route.request().headerValue('X-SHM-Instance-ID')) ?? undefined,
      );
      await releaseMutation.promise;
      await route.continue();
    });
    const submit = async (): Promise<void> => {
      if (method === 'PATCH') {
        await setBrightness(brightness, '102');
      } else {
        await card.locator('button[data-screen="save"]').click();
        await card.locator('[data-action="save"][data-slot="1"]').click();
      }
    };
    try {
      await submit();
      expect(await mutationStarted.promise).toBe(initialInstance);
      await demo.restart();
      const marker = await request.patch(new URL('/api/zones/strip_b', demo.url).href, {
        data: { power: true },
      });
      expect(marker.ok()).toBe(true);
      const conflict = page.waitForResponse(`**${path}`);
      const refreshed = page.waitForResponse('**/api/config');
      releaseMutation.resolve();
      const response = await conflict;
      expect(response.status()).toBe(409);
      expect(await response.headerValue('X-SHM-Instance-ID')).not.toBe(initialInstance);
      expect((await refreshed).ok()).toBe(true);
      const current = (await (await request.get(stateUrl)).json()) as StateMessage;
      expect(current.zones.strip_a).toEqual(original.zones.strip_a);
      expect(current.library).toEqual(original.library);
      expect(attempts).toBe(1);
      await expect(page.locator('#toast')).toContainText('The light server restarted.');
      await expect(page.locator('button.power[data-scene="strip_b"]')).toHaveAttribute(
        'aria-pressed',
        'true',
      );

      if (method === 'PATCH') await expect(brightness).toHaveValue(initialBrightness);
      const updated = page.waitForResponse(`**${path}`);
      await submit();
      const fresh = await updated;
      expect(fresh.ok()).toBe(true);
      expect(await fresh.request().headerValue('X-SHM-Instance-ID')).toBe(current.sync.instance_id);
      expect(attempts).toBe(2);
    } finally {
      releaseMutation.resolve();
    }
  });
}

test('two panels synchronize changes and recover after a WebSocket disconnect', async ({
  context,
  page,
  demoUrl,
}) => {
  const second = await context.newPage();
  let firstSocket: WebSocketRoute | undefined;
  let disconnected = false;
  await second.routeWebSocket('**/api/ws', async (route) => {
    if (disconnected) {
      // Hold reconnects until the other panel has made its offline edit.
      await route.close();
      return;
    }
    const server = route.connectToServer();
    firstSocket ??= server;
  });
  await Promise.all([page.goto(demoUrl), second.goto(demoUrl)]);
  const power = page.locator('button.power[data-scene="strip_a"]');
  const remotePower = second.locator('button.power[data-scene="strip_a"]');
  await expect(remotePower).toHaveAttribute('aria-pressed', 'false');
  await expect.poll(() => Boolean(firstSocket)).toBe(true);
  await power.click();
  await expect(remotePower).toHaveAttribute('aria-pressed', 'true');

  const brightness = page.locator('input[data-scene="strip_a"][data-field="brightness"]');
  const remoteBrightness = second.locator('input[data-scene="strip_a"][data-field="brightness"]');
  const initialBrightness = await remoteBrightness.inputValue();
  await remoteBrightness.dispatchEvent('pointerdown');
  await setBrightness(brightness, '102');
  await expect(second.locator('#log-stats')).toContainText('REV 0002');
  await expect(remoteBrightness).toHaveValue(initialBrightness);
  await remoteBrightness.dispatchEvent('pointercancel');
  await expect(remoteBrightness).toHaveValue(initialBrightness);
  await expect(remoteBrightness).toHaveValue('102');

  disconnected = true;
  await firstSocket?.close();
  await expect(second.locator('#connection')).toContainText('RECONNECTING');
  const patched = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/zones/strip_a') && response.request().method() === 'PATCH',
  );
  await power.click();
  expect((await patched).ok()).toBe(true);
  await expect(remotePower).toHaveAttribute('aria-pressed', 'true');
  disconnected = false;
  await expect(remotePower).toHaveAttribute('aria-pressed', 'false');
});

test('a resumed panel drops a stale fader hold and catches up on pageshow', async ({
  context,
  page,
  demoUrl,
}) => {
  const second = await context.newPage();
  let blocked = false;
  let remoteSocket: WebSocketRoute | undefined;
  await second.routeWebSocket('**/api/ws', async (route) => {
    if (blocked) await route.close();
    else remoteSocket = route.connectToServer();
  });
  await Promise.all([page.goto(demoUrl), second.goto(demoUrl)]);
  const brightness = page.locator('input[data-scene="strip_a"][data-field="brightness"]');
  const remoteBrightness = second.locator('input[data-scene="strip_a"][data-field="brightness"]');
  const initialBrightness = await remoteBrightness.inputValue();

  // The finger is lifted while the page is hidden: no pointerup ever arrives.
  await remoteBrightness.dispatchEvent('pointerdown');
  await setBrightness(brightness, '102');
  await expect(second.locator('#log-stats')).toContainText('REV 0001');
  await expect(remoteBrightness).toHaveValue(initialBrightness);
  await second.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect(remoteBrightness).toHaveValue('102');

  // Suspended with its socket gone, the page misses a change; a back-forward cache restore fires
  // pageshow without visibilitychange and reads the state.
  blocked = true;
  await remoteSocket?.close();
  await expect(second.locator('#connection')).toContainText('RECONNECTING');
  // The change must be committed before the resume reads the state: the blocked socket never
  // delivers it, so a read that overtakes the PATCH would leave the panel at 102.
  const patched = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/zones/strip_a') && response.request().method() === 'PATCH',
  );
  await setBrightness(brightness, '40');
  expect((await patched).ok()).toBe(true);
  await expect(remoteBrightness).toHaveValue('102');
  await second.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));
  });
  await expect(remoteBrightness).toHaveValue('40');
});

test('the connection indicator waits for a new socket frame while HTTP state updates', async ({
  page,
  request,
  demoUrl,
}) => {
  const stateUrl = new URL('/api/state', demoUrl).href;
  const sockets: WebSocketRoute[] = [];
  await page.routeWebSocket('**/api/ws', (route) => {
    sockets.push(route);
  });
  const status = page.locator('#connection span:last-child');
  const strip = page.locator('button.power[data-scene="strip_a"]');
  const otherStrip = page.locator('button.power[data-scene="strip_b"]');
  await page.goto(demoUrl);
  await expect(status).toHaveText('CONNECTED');
  await expect(strip).toHaveAttribute('aria-pressed', 'false');
  await expect.poll(() => sockets.length).toBe(1);
  const initial = (await (await request.get(stateUrl)).json()) as StateMessage;
  sockets[0].send(JSON.stringify({ ...initial, mqtt_connected: false }));
  await expect(status).toHaveText('DISCONNECTED');
  await sockets[0].close();
  await expect(status).toHaveText('RECONNECTING');

  const patch = await request.patch(new URL('/api/zones/strip_a', demoUrl).href, {
    data: { power: true },
  });
  expect(patch.ok()).toBe(true);
  // A failed edit makes the panel reload state over HTTP.
  await page.route('**/api/zones/strip_b', (route) => route.fulfill({ status: 503 }));
  const reloaded = page.waitForResponse(stateUrl);
  await otherStrip.click();
  expect((await reloaded).ok()).toBe(true);
  await expect(strip).toHaveAttribute('aria-pressed', 'true');
  await expect(status).toHaveText('RECONNECTING');

  await expect.poll(() => sockets.length).toBe(2);
  await expect(status).toHaveText('RECONNECTING');
  const current = (await (await request.get(stateUrl)).json()) as StateMessage;
  sockets[1].send(JSON.stringify({ ...current, mqtt_connected: false }));
  await expect(status).toHaveText('DISCONNECTED');
  sockets[1].send(JSON.stringify(current));
  await expect(status).toHaveText('CONNECTED');
});

test('a focused fader steps from the latest remote value', async ({ page, request, demoUrl }) => {
  const path = '/api/zones/strip_a';
  const card = page.locator('.scene-card[data-scene="strip_a"]');
  const slider = card.locator('input[data-field="brightness"]');
  const readout = card.locator('[data-value="brightness"]');
  await page.goto(demoUrl);
  await expect(page.locator('#connection span:last-child')).toHaveText('CONNECTED');
  await slider.focus();

  // Remote brightness at 50% is a fractional MIDI position (63.5).
  const remote = await request.patch(new URL(path, demoUrl).href, {
    data: { parts: { 1: { brightness: 50 } } },
  });
  expect(remote.ok()).toBe(true);
  await expect(readout).toHaveText('64');
  await expect(slider).toBeFocused();

  const patched = page.waitForResponse(
    (response) => response.url().endsWith(path) && response.request().method() === 'PATCH',
  );
  await page.keyboard.press('Shift+Equal');
  const response = await patched;
  expect(response.ok()).toBe(true);
  expect(response.request().postDataJSON()).toEqual({
    parts: { 1: { brightness: (64.5 * 100) / 127 } },
  });
  await expect(readout).toHaveText('65');
});

test('a PATCH whose response is lost releases the next edit while the control GET waits', async ({
  page,
  request,
  demoUrl,
}) => {
  const firstApplied = Promise.withResolvers<boolean>();
  const releaseFirst = Promise.withResolvers<void>();
  const getStarted = Promise.withResolvers<void>();
  const releaseGet = Promise.withResolvers<void>();
  const patches: number[] = [];
  const initialGet = page.waitForResponse('**/api/state');
  await page.goto(demoUrl);
  await initialGet;
  await page.route('**/api/zones/strip_a', async (route) => {
    const patch = route.request().postDataJSON() as { parts: { 1: { brightness: number } } };
    patches.push(patch.parts[1].brightness);
    if (patches.length !== 1) return route.continue();
    firstApplied.resolve((await route.fetch()).ok());
    await releaseFirst.promise;
    await route.abort().catch(() => undefined);
  });
  await page.route('**/api/state', async (route) => {
    getStarted.resolve();
    await releaseGet.promise;
    await route.continue().catch(() => undefined);
  });

  try {
    const slider = page.locator('input[data-scene="strip_a"][data-field="brightness"]');
    await setBrightness(slider, '20');
    expect(await firstApplied.promise).toBe(true);
    const applied = await request.get(new URL('/api/state', demoUrl).href);
    expect(await applied.json()).toMatchObject({
      zones: { strip_a: { revision: 1, parts: [{ brightness: (20 * 100) / 127 }] } },
    });

    await setBrightness(slider, '40');
    await expect(slider).toHaveValue('40');
    const next = page.waitForResponse('**/api/zones/strip_a');
    await getStarted.promise;
    expect((await next).ok()).toBe(true);
    await expect(
      page.locator('.log-body').filter({ hasText: 'Request timed out (3 s)' }),
    ).toBeVisible();
    await expect(page.locator('#toast')).toHaveText('Request timed out (3 s)');
    await expect(slider).toHaveValue('40');
    expect(patches).toEqual([(20 * 100) / 127, (40 * 100) / 127]);
  } finally {
    releaseFirst.resolve();
    releaseGet.resolve();
  }
});
