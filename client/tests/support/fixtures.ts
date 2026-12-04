// Playwright fixtures for the panel tests: a fake API serving the built panel per test, and the
// panel opened in a page at the project's viewport and device scale, fonts loaded.
import { existsSync } from 'node:fs';

import { expect, test as base } from '@playwright/test';

import { DIST, type FakeApi, type Initial, panelState, startFakeApi } from './fake-api.ts';
import { PAGE_HELPERS, Panel } from './panel.ts';
import { withParts } from './parts.ts';

export const test = base.extend<{ api: FakeApi; panel: Panel }, { initial: Initial }>({
  // The Python export runs once per worker; each test serves its own copy.
  initial: [
    // eslint-disable-next-line no-empty-pattern -- Playwright fixtures take their dependencies by destructuring
    async ({}, use) => {
      await use(panelState());
    },
    { scope: 'worker' },
  ],
  api: async ({ initial }, use) => {
    const api = await startFakeApi(initial);
    await use(api);
    await api.close();
  },
  panel: async ({ page, api, deviceScaleFactor }, use) => {
    if (!existsSync(`${DIST}index.html`)) throw new Error('Run `pnpm build` in client/ first');
    const cdp = await page.context().newCDPSession(page);
    // Emulation is per DevTools session: the session that takes the screenshots
    // (Panel.screenshot) needs the page's metrics, set before the panel loads.
    const viewport = page.viewportSize();
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: viewport?.width ?? 0,
      height: viewport?.height ?? 0,
      deviceScaleFactor: deviceScaleFactor ?? 1,
      mobile: false,
    });
    await page.addInitScript(PAGE_HELPERS);
    await page.goto(api.url);
    await page.waitForFunction(() => document.querySelectorAll('.scene-card .power').length === 5);
    await page.evaluate(() => document.fonts.ready);
    expect(
      await page.evaluate(() => document.fonts.check('16px Silkscreen')),
      'Silkscreen did not load',
    ).toBe(true);
    const panel = new Panel(page, deviceScaleFactor ?? 1, api, cdp);
    await panel.frame();
    // Under Playwright, text in the closed KEYS menu (plain `monospace`, laid out but not painted)
    // keeps slightly narrower metrics until the first capture beyond the viewport; the former CDP
    // harness started with the settled ones. One warm-up capture makes both start alike.
    await panel.screenshot({
      top: 0,
      left: 0,
      right: panel.width,
      bottom: await panel.scrollHeight(),
    });
    await panel.frame();
    await use(panel);
  },
});

/** The same panel for the fixture setup with subscenes (tests/support/parts.ts). */
export const partsTest = test.extend<object, { initial: Initial }>({
  initial: [
    // eslint-disable-next-line no-empty-pattern -- Playwright fixtures take their dependencies by destructuring
    async ({}, use) => {
      await use(withParts(panelState()));
    },
    { scope: 'worker' },
  ],
});

/** One test per viewport width and device scale, each against a freshly opened panel. */
export function eachPanel(
  title: string,
  viewports: readonly number[],
  scales: readonly number[],
  check: (panel: Panel) => Promise<void>,
  runner: typeof test = test,
): void {
  runner.describe(title, () => {
    for (const width of viewports) {
      for (const dpr of scales) {
        runner.describe(() => {
          // Narrow viewports stack the cards; their height keeps the whole panel in the layout viewport.
          runner.use({
            viewport: { width, height: width < 620 ? 2800 : 1000 },
            deviceScaleFactor: dpr,
          });
          runner(`${String(width)}px @${String(dpr)}x`, ({ panel }) => check(panel));
        });
      }
    }
  });
}
