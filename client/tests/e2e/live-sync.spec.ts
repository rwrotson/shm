import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

import { expect, test as base, type WebSocketRoute } from '@playwright/test';

const serverRoot = fileURLToPath(new URL('../../../server/', import.meta.url));

const test = base.extend<{ demoUrl: string }>({
  demoUrl: async ({ request }, use) => {
    const data = await mkdtemp(join(tmpdir(), 'shm-e2e-'));
    const python = join(serverRoot, '.venv/bin/python');
    const localPython = existsSync(python);
    const args = ['scripts/dev_server.py', '--port', '0', '--config', 'tests/fixtures/setup.toml'];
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
    try {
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
      await use(url);
    } finally {
      lines.close();
      process.kill();
      await exited;
      await rm(data, { recursive: true, force: true });
    }
  },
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
  await brightness.evaluate((input: HTMLInputElement) => {
    input.value = '102';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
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
