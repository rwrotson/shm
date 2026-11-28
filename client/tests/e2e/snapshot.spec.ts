// Regression snapshot of the whole panel: for every viewport, device scale and UI state it hashes the
// DOM, the computed style and box of every element, and the screenshot pixels, and compares them with
// tests/e2e/snapshots.json. A refactoring that changes none of them changes nothing a user can see.
//
//   pnpm test:snapshot                            compare with the stored hashes
//   SNAPSHOT_UPDATE=1 pnpm test:snapshot          store new hashes (after an intended change)
//   SNAPSHOT_DUMP=<dir> pnpm test:snapshot        also write full dumps per viewport, for diffing
//
// Pixels depend on the Chrome build, so the stored hashes are tied to its major version; with another
// version the test is skipped instead of failing.
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';

import { assert } from '../support/assert.ts';
import { test } from '../support/fixtures.ts';
import type { Panel } from '../support/panel.ts';
import { sleep } from '../support/panel.ts';

const BASELINE = new URL('snapshots.json', import.meta.url);
const VIEWPORTS = [1440, 1493, 1000, 375];
const SCALES = [1, 2];
const update = process.env.SNAPSHOT_UPDATE === '1';
const dumpDir = process.env.SNAPSHOT_DUMP;

type Hashes = { dom: string; styles: string; pixels: string };
type Baseline = { chrome: string; states: Record<string, Hashes> };
type Dump = { dom: string; styles: string[] };

const sha = (data: string | Uint8Array): string =>
  createHash('sha256').update(data).digest('hex').slice(0, 32);
const major = (version: string) => version.split('.')[0];

// Time-dependent parts are left out: the connection status, the toast, log rows and stats.
const DUMP = `(() => {
  const skip = e => e.closest("#log li, #toast, #connection");
  const clone = document.body.cloneNode(true);
  clone.querySelectorAll("#log li, #connection").forEach(e => e.remove());
  clone.querySelector("#log-stats").textContent = "";
  clone.querySelector("#toast").textContent = "";
  const dom = clone.innerHTML.replace(/>\\s+</g, "><").replace(/\\s+/g, " ");
  // Elements by tag and box, not by class, so a class rename keeps the style hash.
  const styles = [...document.body.querySelectorAll("*")].filter(e => !skip(e)).map(e => {
    const cs = getComputedStyle(e);
    const props = [...cs].filter(p => !p.startsWith("--")).map(p => p + ":" + cs.getPropertyValue(p)).sort();
    const r = e.getBoundingClientRect();
    return e.tagName + "|" + [r.x, r.y, r.width, r.height].join(",") + "|" + props.join(";");
  });
  return { dom, styles, width: document.documentElement.clientWidth, height: document.documentElement.scrollHeight };
})()`;

async function capture(
  page: Panel,
  name: string,
  hashes: Record<string, Hashes>,
  dumps: Record<string, Dump>,
): Promise<void> {
  await sleep(120);
  await page.frame();
  const dump = await page.evaluate<Dump & { width: number; height: number }>(DUMP);
  const shot = await page.screenshot({ left: 0, top: 0, right: dump.width, bottom: dump.height });
  hashes[`${String(page.width)}@${String(page.dpr)}:${name}`] = {
    dom: sha(dump.dom),
    styles: sha(dump.styles.join('\n')),
    pixels: sha(shot.data),
  };
  dumps[name] = { dom: dump.dom, styles: dump.styles };
}

// Every screen of a strip and a Zigbee scene, the TIME editor, focused parameters and the KEYS menu.
async function walk(page: Panel, hashes: Record<string, Hashes>): Promise<void> {
  // No animations or transitions; status texts hidden, they depend on time.
  await page.evaluate(`(() => { const s = document.createElement("style");
    s.textContent = "*{animation:none!important;transition:none!important} #connection, #toast { visibility: hidden !important; }";
    document.head.append(s); })()`);
  await page.frame();
  const dumps: Record<string, Dump> = {};
  await capture(page, 'ctrl', hashes, dumps);
  const ids = await page.evaluate<string[]>(
    `[...document.querySelectorAll("#scenes > article")].map(c => c.dataset.scene)`,
  );
  for (const index of [0, 2]) {
    const card = `document.querySelectorAll("#scenes > article")[${String(index)}]`;
    for (const tab of ['save', 'load', 'conf', 'time']) {
      await page.evaluate(`${card}.querySelector('[data-key="tab:${tab}"]').click()`);
      await capture(page, `${String(index)}-${tab}`, hashes, dumps);
    }
    await page.evaluate(`${card}.querySelector('[data-action="add"]').click()`);
    await capture(page, `${String(index)}-time-editor`, hashes, dumps);
    await page.press('Escape');
    await page.press('Escape');
    await capture(page, `${String(index)}-back`, hashes, dumps);
  }
  assert(ids.length === 5, 'five scenes');
  await page.press('h');
  await capture(page, 'focus-hue', hashes, dumps);
  await page.press('m');
  await capture(page, 'focus-mask', hashes, dumps);
  await page.press('k');
  await capture(page, 'keymap', hashes, dumps);
  if (dumpDir) {
    mkdirSync(dumpDir, { recursive: true });
    writeFileSync(
      `${dumpDir}/${String(page.width)}-${String(page.dpr)}.json`,
      JSON.stringify(dumps),
    );
  }
}

const baseline: Baseline | undefined = existsSync(BASELINE)
  ? (JSON.parse(readFileSync(BASELINE, 'utf8')) as Baseline)
  : undefined;
const hashes: Record<string, Hashes> = {};
let chrome = '';

// One test per viewport and scale, in one worker, so an update stores all of them together.
test.describe('panel snapshot: DOM, styles and pixels of every state', () => {
  test.describe.configure({ mode: 'serial' });

  test.beforeAll(({ browser }) => {
    chrome = browser.version();
    test.skip(
      !update && !baseline,
      'No tests/e2e/snapshots.json: run with SNAPSHOT_UPDATE=1 first',
    );
    test.skip(
      !update && baseline !== undefined && major(baseline.chrome) !== major(chrome),
      `Snapshot hashes are for Chrome ${baseline?.chrome ?? ''}, this is ${chrome}: not compared. Store new ones from a known-good build.`,
    );
  });

  for (const width of VIEWPORTS) {
    for (const dpr of SCALES) {
      test.describe(() => {
        test.use({
          viewport: { width, height: width < 620 ? 2800 : 1000 },
          deviceScaleFactor: dpr,
        });
        test(`${String(width)}px @${String(dpr)}x`, async ({ panel }) => {
          const prefix = `${String(width)}@${String(dpr)}:`;
          await walk(panel, hashes);
          if (update || !baseline) return;
          const states = (record: Record<string, Hashes>) =>
            Object.keys(record).filter((state) => state.startsWith(prefix));
          const differences: string[] = [];
          for (const state of new Set([...states(baseline.states), ...states(hashes)])) {
            const expected = baseline.states[state];
            const actual = hashes[state];
            if (!expected || !actual) {
              differences.push(`${state}: ${expected ? 'missing' : 'new'}`);
              continue;
            }
            const kinds = (['dom', 'styles', 'pixels'] as const).filter(
              (kind) => expected[kind] !== actual[kind],
            );
            if (kinds.length) differences.push(`${state}: ${kinds.join(', ')}`);
          }
          // A summary by kind first: "dom" alone after a markup-only change, "styles"/"pixels" when it shows.
          const kinds = new Map<string, number>();
          for (const line of differences) {
            const kind = line.split(': ')[1] ?? '';
            kinds.set(kind, (kinds.get(kind) ?? 0) + 1);
          }
          const summary = [...kinds].map(([kind, count]) => `${String(count)}× ${kind}`).join(', ');
          assert(
            differences.length === 0,
            `${String(differences.length)} snapshot differences (${summary}):\n${differences.join('\n')}`,
          );
        });
      });
    }
  }

  test.afterAll(() => {
    if (!update) return;
    const count = Object.keys(hashes).length;
    assert(
      count === VIEWPORTS.length * SCALES.length * 16,
      `only ${String(count)} states captured`,
    );
    writeFileSync(
      BASELINE,
      `${JSON.stringify({ chrome, states: hashes } satisfies Baseline, null, 1)}\n`,
    );
  });
});
