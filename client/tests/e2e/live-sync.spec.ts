import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

import { expect, test as base, type Locator, type WebSocketRoute } from '@playwright/test';

import type { SetupConfig } from '../../src/core/types.ts';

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
          const response = await request.get(new URL('/api/state', url).href);
          return response.status();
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

test('CONF shows individual LED counts from the live API and supports older servers', async ({
  page,
  demoUrl,
}) => {
  const card = page.locator('.scene-card[data-scene="strip_b"]');
  const conf = card.locator('button[data-screen="conf"]');
  const rows = card.locator('.device-row.is-static');

  await page.goto(demoUrl);
  await conf.click();
  await expect(rows.locator('.row-name')).toHaveText(['STRIP_B_1', 'STRIP_B_2']);
  await expect(rows.locator('.row-value')).toHaveText(['280 LED', '320 LED']);

  await page.route('**/api/config', async (route) => {
    const response = await route.fetch();
    const config = (await response.json()) as SetupConfig;
    for (const scene of config.scenes) delete scene.strips;
    await route.fulfill({ response, json: config });
  });
  await page.reload();
  await conf.click();
  await expect(rows.locator('.row-name')).toHaveText(['STRIP_B_1', 'STRIP_B_2']);
  await expect(rows.locator('.row-value')).toHaveText(['', '']);
});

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
    const patch = route.request().postDataJSON() as { brightness: number };
    patches.push(patch.brightness);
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
      zones: { strip_a: { revision: 1, brightness: (20 * 100) / 127 } },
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
