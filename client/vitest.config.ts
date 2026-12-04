import { defineConfig, mergeConfig } from 'vitest/config';

import viteConfig from './vite.config.ts';

export default defineConfig((env) =>
  mergeConfig(viteConfig(env), {
    test: {
      // The modules under unit test build strings and numbers; no DOM is needed.
      environment: 'node',
      include: ['tests/unit/**/*.test.ts'],
      sequence: { shuffle: true },
      restoreMocks: true,
      testTimeout: 10_000,
      coverage: {
        provider: 'v8',
        // The pure modules; the DOM parts are covered by the Playwright tests.
        include: [
          'src/core/**/*.ts',
          'src/net/{http,library,patch-queue,setup,socket,sync,throttle}.ts',
          'src/state/{events,store}.ts',
          'src/ui/{html,list-row,pixel-label,zone-fader}.ts',
        ],
        thresholds: { lines: 90, branches: 85, functions: 85, statements: 90 },
      },
    },
  }),
);
