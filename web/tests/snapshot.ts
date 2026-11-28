// Regression snapshot of the whole panel: for every viewport, device scale and UI state it hashes the
// DOM, the computed style and box of every element, and the screenshot pixels, and compares them with
// web/tests/snapshots.json. A refactoring that changes none of them changes nothing a user can see.
//
//   deno task test:snapshot                       compare with the stored hashes
//   SNAPSHOT_UPDATE=1 deno task test:snapshot     store new hashes (after an intended change)
//   SNAPSHOT_DUMP=<dir> deno task test:snapshot   also write full dumps per viewport, for diffing
//
// Pixels depend on the Chrome build, so the stored hashes are tied to its version; with another
// version the test reports and skips instead of failing. Not part of test:web: it takes minutes.
import { assert } from "./assert.ts";
import { chromePath, eachPanel, type Page } from "./browser.ts";

const BASELINE = new URL("snapshots.json", import.meta.url);
const VIEWPORTS = [1440, 1493, 1000, 375];
const SCALES = [1, 2];
const update = Deno.env.get("SNAPSHOT_UPDATE") === "1";
const dumpDir = Deno.env.get("SNAPSHOT_DUMP");

type Hashes = { dom: string; styles: string; pixels: string };
type Baseline = { chrome: string; states: Record<string, Hashes> };
type Dump = { dom: string; styles: string[] };

async function sha(data: string | Uint8Array): Promise<string> {
  const bytes = typeof data === "string" ? new TextEncoder().encode(data) : data;
  const digest = await crypto.subtle.digest("SHA-256", bytes as Uint8Array<ArrayBuffer>);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
}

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

async function capture(page: Page, name: string, hashes: Record<string, Hashes>, dumps: Record<string, Dump>): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 120));
  await page.frame();
  const dump = await page.evaluate<Dump & { width: number; height: number }>(DUMP);
  const shot = await page.screenshot({ left: 0, top: 0, right: dump.width, bottom: dump.height });
  hashes[`${page.width}@${page.dpr}:${name}`] = { dom: await sha(dump.dom), styles: await sha(dump.styles.join("\n")), pixels: await sha(shot.data) };
  dumps[name] = { dom: dump.dom, styles: dump.styles };
}

// Every screen of a strip and a Zigbee scene, the TIME editor, focused parameters and the KEYS menu.
async function walk(page: Page, hashes: Record<string, Hashes>): Promise<void> {
  // No animations or transitions; status texts hidden, they depend on time.
  await page.evaluate(`(() => { const s = document.createElement("style");
    s.textContent = "*{animation:none!important;transition:none!important} #connection, #toast { visibility: hidden !important; }";
    document.head.append(s); })()`);
  await page.frame();
  const dumps: Record<string, Dump> = {};
  await capture(page, "ctrl", hashes, dumps);
  const ids = await page.evaluate<string[]>(`[...document.querySelectorAll("#scenes > article")].map(c => c.dataset.scene)`);
  for (const index of [0, 2]) {
    const card = `document.querySelectorAll("#scenes > article")[${index}]`;
    for (const tab of ["save", "load", "conf", "time"]) {
      await page.evaluate(`${card}.querySelector('[data-key="tab:${tab}"]').click()`);
      await capture(page, `${index}-${tab}`, hashes, dumps);
    }
    await page.evaluate(`${card}.querySelector('[data-action="add"]').click()`);
    await capture(page, `${index}-time-editor`, hashes, dumps);
    await page.press("Escape", "Escape", 27);
    await page.press("Escape", "Escape", 27);
    await capture(page, `${index}-back`, hashes, dumps);
  }
  assert(ids.length === 5, "five scenes");
  await page.press("h", "KeyH", 72);
  await capture(page, "focus-hue", hashes, dumps);
  await page.press("m", "KeyM", 77);
  await capture(page, "focus-mask", hashes, dumps);
  await page.press("k", "KeyK", 75);
  await capture(page, "keymap", hashes, dumps);
  if (dumpDir) {
    await Deno.mkdir(dumpDir, { recursive: true });
    await Deno.writeTextFile(`${dumpDir}/${page.width}-${page.dpr}.json`, JSON.stringify(dumps));
  }
}

Deno.test({ name: "panel snapshot: DOM, styles and pixels of every state", ignore: !chromePath }, async (t) => {
  const hashes: Record<string, Hashes> = {};
  let chrome = "";
  await eachPanel(t, VIEWPORTS, SCALES, async (page) => {
    chrome ||= (await page.evaluate<string>("navigator.userAgent")).match(/Chrome\/([\d.]+)/)?.[1] ?? "unknown";
    await walk(page, hashes);
  });
  if (update) {
    await Deno.writeTextFile(BASELINE, JSON.stringify({ chrome, states: hashes } satisfies Baseline, null, 1) + "\n");
    console.log(`stored ${Object.keys(hashes).length} states for Chrome ${chrome}`);
    return;
  }
  let baseline: Baseline;
  try {
    baseline = JSON.parse(await Deno.readTextFile(BASELINE));
  } catch {
    throw new Error("No web/tests/snapshots.json: run with SNAPSHOT_UPDATE=1 first");
  }
  if (baseline.chrome !== chrome) {
    console.warn(`Snapshot hashes are for Chrome ${baseline.chrome}, this is ${chrome}: not compared. Store new ones from a known-good build.`);
    return;
  }
  const differences: string[] = [];
  for (const state of new Set([...Object.keys(baseline.states), ...Object.keys(hashes)])) {
    const expected = baseline.states[state], actual = hashes[state];
    if (!expected || !actual) {
      differences.push(`${state}: ${expected ? "missing" : "new"}`);
      continue;
    }
    const kinds = (["dom", "styles", "pixels"] as const).filter((kind) => expected[kind] !== actual[kind]);
    if (kinds.length) differences.push(`${state}: ${kinds.join(", ")}`);
  }
  // A summary by kind first: "dom" alone after a markup-only change, "styles"/"pixels" when it shows.
  const kinds = new Map<string, number>();
  for (const line of differences) kinds.set(line.split(": ")[1], (kinds.get(line.split(": ")[1]) ?? 0) + 1);
  const summary = [...kinds].map(([kind, count]) => `${count}× ${kind}`).join(", ");
  assert(differences.length === 0, `${differences.length} snapshot differences (${summary}):\n${differences.slice(0, 40).join("\n")}`);
});
