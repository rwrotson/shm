// Shared harness for the pixel tests: serves the built panel, drives headless Chrome over the
// DevTools protocol and decodes screenshots. No downloaded modules.
import { assert, assertEquals } from "./assert.ts";
import type { SetupConfig } from "../core/types.ts";

export const ROOT = new URL("../../", import.meta.url);
export const WEB = new URL("web/", ROOT);

function findChrome(): string | undefined {
  const candidates = [
    Deno.env.get("CHROME_PATH"),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
  ];
  return candidates.find((path) => {
    if (!path) return false;
    try {
      return Deno.statSync(path).isFile;
    } catch {
      return false;
    }
  });
}

export const chromePath = findChrome();

// The abstract test setup shared with the Python tests, never the user's config/setup.toml.
export const FIXTURE = "server/tests/fixtures/setup.toml";

// The server's uv environment (`cd server && uv sync`), where the `app` package is installed.
export const PYTHON = new URL("server/.venv/bin/python", ROOT).pathname;

async function panelState(): Promise<string> {
  // The first Zigbee scene starts with lamps 2 and 5 masked off, so MASK shows both lit and dark zones.
  const script = "import json; from app.core.config import load_setup; from app.devices.zones import initial_zones; " +
    `setup = load_setup('${FIXTURE}'); ` +
    "zones = {k: {**v.json(), 'online': True} for k, v in initial_zones(setup).items()}; " +
    "first = next(z for z in zones.values() if z['kind'] == 'zigbee'); " +
    "first['active'] = [first['devices'][i] for i in (0, 2, 3)]; " +
    "library = {'slots': 8, 'presets': {}, 'schedule': {}}; " +
    "print(json.dumps({'config': setup.public(), 'state': {'zones': zones, 'library': library, 'mqtt_connected': True}}))";
  const output = await new Deno.Command(PYTHON, { args: ["-c", script], cwd: ROOT, stdout: "piped" }).output();
  assert(output.success, `${PYTHON} could not export the initial state`);
  return new TextDecoder().decode(output.stdout);
}

const contentTypes: Record<string, string> = {
  html: "text/html",
  css: "text/css",
  js: "text/javascript",
  svg: "image/svg+xml",
  woff2: "font/woff2",
};

// deno-lint-ignore no-explicit-any
type Json = any;
export type Request = { method: string; path: string; body: Json };
export type Served = { server: Deno.HttpServer<Deno.NetAddr>; patches: { zone: string; patch: Record<string, unknown> }[]; requests: Request[] };

const PRESET_FIELDS: Record<string, string[]> = {
  strip: ["power", "hue", "saturation", "brightness", "effect", "velocity"],
  zigbee: ["power", "hue", "saturation", "brightness", "active"],
};

// The library endpoints of server/src/app/api/, simplified: presets and schedule entries, recorded in `requests`.
function library(state: Json, zone: string, method: string, rest: string, body: Json): Json | undefined {
  const { presets, schedule } = state.library;
  const scene = state.zones[zone];
  const slot = rest.match(/^\/presets\/(\d+)(\/load)?$/);
  if (slot && method === "PUT") {
    const preset = {
      name: body?.name ? String(body.name).toUpperCase() : null,
      state: Object.fromEntries(PRESET_FIELDS[scene.kind].map((key) => [key, scene[key]])),
    };
    (presets[zone] ??= {})[slot[1]] = preset;
    return preset;
  }
  if (slot && method === "DELETE") {
    delete presets[zone]?.[slot[1]];
    return {};
  }
  if (slot && slot[2] && method === "POST") {
    Object.assign(scene, presets[zone][slot[1]].state, { preset: Number(slot[1]) });
    scene.revision += 1;
    return scene;
  }
  const entries = (schedule[zone] ??= []);
  if (rest === "/schedule" && method === "POST") {
    const entry = { id: `e${entries.length + 1}`, enabled: true, ...body };
    entries.push(entry);
    return entry;
  }
  const entry = rest.match(/^\/schedule\/(\w+)$/);
  if (entry && method === "PUT") return Object.assign(entries.find((item: Json) => item.id === entry[1]), body);
  if (entry && method === "DELETE") {
    schedule[zone] = entries.filter((item: Json) => item.id !== entry[1]);
    return {};
  }
  return undefined;
}

// Serves the built panel and a minimal API: GET /api/config, GET /api/state, PATCH /api/zones/{id} (merged and echoed).
function serve(initial: string): Served {
  const { config, state } = JSON.parse(initial);
  const patches: Served["patches"] = [];
  const requests: Request[] = [];
  const server = Deno.serve({ hostname: "127.0.0.1", port: 0, onListen() {} }, async (request) => {
    const path = new URL(request.url).pathname;
    const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
    if (path === "/api/config") return json(config);
    if (path === "/api/state") return json(state);
    const zone = path.match(/^\/api\/zones\/(\w+)$/)?.[1];
    if (zone && request.method === "PATCH" && state.zones[zone]) {
      const patch = await request.json();
      patches.push({ zone, patch });
      Object.assign(state.zones[zone], patch, { preset: null });
      state.zones[zone].revision += 1;
      return json(state.zones[zone]);
    }
    const libraryPath = path.match(/^\/api\/zones\/(\w+)(\/.+)$/);
    if (libraryPath && state.zones[libraryPath[1]]) {
      const body = request.method === "PUT" || request.method === "POST" ? await request.json().catch(() => undefined) : undefined;
      requests.push({ method: request.method, path: path.slice("/api/zones".length), body });
      const result = library(state, libraryPath[1], request.method, libraryPath[2], body);
      return result === undefined ? new Response("not found", { status: 404 }) : json(result);
    }
    const file = path === "/" ? "dist/index.html" : path === "/main.js" ? "dist/main.js" : path === "/style.css" ? "dist/style.css" : path.slice(1);
    try {
      const body = await Deno.readFile(new URL(file, WEB));
      return new Response(body, { headers: { "content-type": contentTypes[file.split(".").pop()!] ?? "application/octet-stream" } });
    } catch {
      return new Response("not found", { status: 404 });
    }
  });
  return { server, patches, requests };
}

class Cdp {
  #id = 0;
  // deno-lint-ignore no-explicit-any
  #pending = new Map<number, { resolve: (value: any) => void; reject: (error: Error) => void }>();
  constructor(private socket: WebSocket) {
    socket.onmessage = (event) => {
      const message = JSON.parse(event.data);
      const waiter = this.#pending.get(message.id);
      if (!waiter) return;
      this.#pending.delete(message.id);
      if (message.error) waiter.reject(new Error(message.error.message));
      else waiter.resolve(message.result);
    };
  }

  static async connect(url: string): Promise<Cdp> {
    const socket = new WebSocket(url);
    await new Promise((resolve, reject) => {
      socket.onopen = resolve;
      socket.onerror = reject;
    });
    return new Cdp(socket);
  }

  // deno-lint-ignore no-explicit-any
  send(method: string, params: object = {}, sessionId?: string): Promise<any> {
    const id = ++this.#id;
    this.socket.send(JSON.stringify({ id, method, params, sessionId }));
    return new Promise((resolve, reject) => this.#pending.set(id, { resolve, reject }));
  }

  close(): void {
    this.socket.close();
  }
}

async function launchChrome(path: string) {
  const profile = await Deno.makeTempDir({ prefix: "shm-chrome-" });
  const process = new Deno.Command(path, {
    args: [
      "--headless=new",
      "--remote-debugging-port=0",
      `--user-data-dir=${profile}`,
      "--no-first-run",
      "--no-default-browser-check",
      "--hide-scrollbars",
      "--disable-gpu",
      "about:blank",
    ],
    stdout: "null",
    stderr: "null",
  }).spawn();
  let endpoint = "";
  for (let attempt = 0; attempt < 200 && !endpoint; attempt++) {
    try {
      const [port, target] = (await Deno.readTextFile(`${profile}/DevToolsActivePort`)).split("\n");
      if (port && target) endpoint = `ws://127.0.0.1:${port}${target}`;
    } catch { /* not written yet */ }
    if (!endpoint) await new Promise((resolve) => setTimeout(resolve, 50));
  }
  assert(endpoint, "Chrome did not open a DevTools port");
  const cdp = await Cdp.connect(endpoint);
  const close = async () => {
    cdp.close();
    try {
      process.kill();
    } catch { /* already exited */ }
    await process.status;
    await Deno.remove(profile, { recursive: true }).catch(() => {});
  };
  return { cdp, close };
}

export type Box = { top: number; bottom: number; left: number; right: number };
export type Rgb = [number, number, number];

// Largest channel difference between two colours.
export const distance = (a: Rgb, b: Rgb): number => Math.max(...a.map((value, i) => Math.abs(value - b[i])));

// Helpers in scope of every function run in the page by Page.call (declared here for the type checker):
// the document box of an element or rect, and a CSS colour as RGB.
declare global {
  function pageBox(target: Element | DOMRect): Box;
  function pageRgb(color: string): Rgb;
}
const PAGE_HELPERS = `
  const pageBox = target => {
    const r = target instanceof Element ? target.getBoundingClientRect() : target;
    return { top: r.top + scrollY, bottom: r.bottom + scrollY, left: r.left + scrollX, right: r.right + scrollX };
  };
  const pageRgb = color => color.match(/\\d+/g).slice(0, 3).map(Number);`;

// A decoded screenshot in device pixels, with helpers to map CSS coordinates into it.
export class Shot {
  constructor(
    readonly width: number,
    readonly height: number,
    readonly data: Uint8Array,
    private channels: number,
    readonly dpr: number,
    readonly originX: number,
    readonly originY: number,
  ) {}

  x(css: number): number {
    return Math.round((css - this.originX) * this.dpr);
  }
  y(css: number): number {
    return Math.round((css - this.originY) * this.dpr);
  }

  rgb(x: number, y: number): [number, number, number] {
    const i = (y * this.width + x) * this.channels;
    return [this.data[i], this.data[i + 1], this.data[i + 2]];
  }

  lum(x: number, y: number): number {
    const [r, g, b] = this.rgb(x, y);
    return (r + g + b) / 3;
  }
}

async function inflate(bytes: Uint8Array<ArrayBuffer>): Promise<Uint8Array> {
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

export async function decodePng(png: Uint8Array): Promise<{ width: number; height: number; channels: number; data: Uint8Array }> {
  const view = new DataView(png.buffer, png.byteOffset, png.byteLength);
  let offset = 8, width = 0, height = 0, channels = 0;
  const parts: Uint8Array[] = [];
  while (offset < png.length) {
    const length = view.getUint32(offset);
    const type = new TextDecoder().decode(png.subarray(offset + 4, offset + 8));
    const chunk = png.subarray(offset + 8, offset + 8 + length);
    if (type === "IHDR") {
      width = view.getUint32(offset + 8);
      height = view.getUint32(offset + 12);
      assert(chunk[8] === 8 && chunk[12] === 0, "unsupported PNG depth or interlace");
      channels = { 2: 3, 6: 4 }[chunk[9]] ?? 0;
      assert(channels, `unsupported PNG colour type ${chunk[9]}`);
    }
    if (type === "IDAT") parts.push(chunk);
    offset += 12 + length;
  }
  const compressed = new Uint8Array(parts.reduce((sum, part) => sum + part.length, 0));
  parts.reduce((at, part) => (compressed.set(part, at), at + part.length), 0);
  const raw = await inflate(compressed);
  const stride = width * channels;
  const data = new Uint8Array(height * stride);
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)];
    const source = y * (stride + 1) + 1, target = y * stride;
    for (let x = 0; x < stride; x++) {
      const a = x >= channels ? data[target + x - channels] : 0;
      const b = y > 0 ? data[target - stride + x] : 0;
      const c = x >= channels && y > 0 ? data[target - stride + x - channels] : 0;
      let predictor = 0;
      if (filter === 1) predictor = a;
      else if (filter === 2) predictor = b;
      else if (filter === 3) predictor = (a + b) >> 1;
      else if (filter === 4) {
        const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
        predictor = pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
      }
      data[target + x] = (raw[source + x] + predictor) & 255;
    }
  }
  return { width, height, channels, data };
}

export class Page {
  constructor(
    private cdp: Cdp,
    private session: string,
    readonly width: number,
    readonly dpr: number,
    readonly patches: Served["patches"] = [],
    readonly requests: Request[] = [],
  ) {}

  async evaluate<T>(expression: string): Promise<T> {
    const result = await this.cdp.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true }, this.session);
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text);
    return result.result.value as T;
  }

  // Runs a self-contained function in the page with JSON arguments.
  // deno-lint-ignore no-explicit-any
  call<T>(fn: (...args: any[]) => T | Promise<T>, ...args: unknown[]): Promise<T> {
    return this.evaluate<T>(`(() => {${PAGE_HELPERS}
  return (${fn})(...${JSON.stringify(args)});
})()`);
  }

  // A real key press through the browser's input pipeline (keydown reaches page listeners).
  async press(key: string, code: string, keyCode: number, modifiers = 0): Promise<void> {
    const event = { key, code, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode, modifiers };
    await this.cdp.send("Input.dispatchKeyEvent", { type: "rawKeyDown", ...event }, this.session);
    if (key.length === 1) await this.cdp.send("Input.dispatchKeyEvent", { type: "char", text: key, ...event }, this.session);
    await this.cdp.send("Input.dispatchKeyEvent", { type: "keyUp", ...event }, this.session);
  }

  async frame(): Promise<void> {
    await this.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))");
  }

  async screenshot(clip: Box): Promise<Shot> {
    const result = await this.cdp.send("Page.captureScreenshot", {
      format: "png",
      captureBeyondViewport: true,
      clip: { x: clip.left, y: clip.top, width: clip.right - clip.left, height: clip.bottom - clip.top, scale: 1 },
    }, this.session);
    const png = Uint8Array.from(atob(result.data), (character) => character.charCodeAt(0));
    const { width, height, channels, data } = await decodePng(png);
    return new Shot(width, height, data, channels, this.dpr, clip.left, clip.top);
  }
}

// The setup the harness serves (GET /api/config).
export const setupConfig = (page: Page): Promise<SetupConfig> => page.evaluate<SetupConfig>(`fetch("/api/config").then(response => response.json())`);

// Waits until the panel has sent `count` PATCH commands in total, then for a frame.
export async function waitForPatches(page: Page, count: number): Promise<void> {
  for (let attempt = 0; attempt < 100 && page.patches.length < count; attempt++) await new Promise((r) => setTimeout(r, 20));
  assertEquals(page.patches.length, count, "PATCH requests");
  await page.frame();
}

// Waits until the panel has sent `count` library requests in total and reloaded the state after the last.
export async function waitForRequests(page: Page, count: number): Promise<void> {
  for (let attempt = 0; attempt < 100 && page.requests.length < count; attempt++) await new Promise((r) => setTimeout(r, 20));
  assertEquals(page.requests.length, count, "library requests");
  await new Promise((r) => setTimeout(r, 80));
  await page.frame();
}

// Opens the panel once per viewport and device scale and runs `check` against it.
export async function eachPanel(t: Deno.TestContext, viewports: number[], scales: number[], check: (page: Page) => Promise<void>): Promise<void> {
  try {
    await Deno.stat(new URL("dist/main.js", WEB));
  } catch {
    throw new Error("Run `deno task build` first");
  }
  const { server, patches, requests } = serve(await panelState());
  const { cdp, close } = await launchChrome(chromePath!);
  try {
    const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
    for (const width of viewports) {
      for (const dpr of scales) {
        await t.step(`${width}px @${dpr}x`, async () => {
          await cdp.send("Emulation.setDeviceMetricsOverride", { width, height: width < 620 ? 2800 : 1000, deviceScaleFactor: dpr, mobile: false }, sessionId);
          await cdp.send("Page.navigate", { url: `http://127.0.0.1:${server.addr.port}/` }, sessionId);
          const page = new Page(cdp, sessionId, width, dpr, patches, requests);
          await page.evaluate(`new Promise((resolve, reject) => {
            const started = Date.now();
            const poll = async () => {
              if (document.querySelectorAll(".scene-card .power").length === 5) { await document.fonts.ready; resolve(true); }
              else if (Date.now() - started > 10000) reject(new Error("panel did not render"));
              else setTimeout(poll, 50);
            };
            poll();
          })`);
          assert(await page.evaluate<boolean>(`document.fonts.check("16px Silkscreen")`), "Silkscreen did not load");
          await page.frame();
          await check(page);
        });
      }
    }
  } finally {
    await close();
    await server.shutdown();
  }
}

// Rows (or columns) that carry ink in a region: contrast against `background` above `threshold`.
export function inked(shot: Shot, region: Box, background: [number, number, number], axis: "rows" | "columns", threshold = 24): number[] {
  const result: number[] = [];
  const [outer0, outer1, inner0, inner1] = axis === "rows"
    ? [region.top, region.bottom, region.left, region.right]
    : [region.left, region.right, region.top, region.bottom];
  for (let a = outer0; a < outer1; a++) {
    for (let b = inner0; b < inner1; b++) {
      const [x, y] = axis === "rows" ? [b, a] : [a, b];
      const [r, g, bl] = shot.rgb(x, y);
      if (Math.max(Math.abs(r - background[0]), Math.abs(g - background[1]), Math.abs(bl - background[2])) > threshold) {
        result.push(a);
        break;
      }
    }
  }
  return result;
}
