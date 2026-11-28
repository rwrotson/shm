import { defineConfig } from '@playwright/test';

const isCI = Boolean(process.env.CI);

// The pixel tests need exact rendering: the system Chrome (`channel: 'chrome'`; tests/e2e/snapshots.json
// records its version, 157.0.8103.52 when stored) in headless mode with software compositing, like the
// former CDP harness, whose 128 snapshot states it reproduces hash for hash. Each test serves the built
// panel (`pnpm build`) and a fake API itself (tests/support/fixtures.ts).
export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: true,
  forbidOnly: isCI,
  reporter: isCI ? [['github'], ['html', { open: 'never' }]] : 'list',
  timeout: 120_000,
  use: {
    channel: 'chrome',
    headless: true,
    launchOptions: { args: ['--disable-gpu', '--hide-scrollbars'] },
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chrome' }],
});
