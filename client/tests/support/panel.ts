// The panel open in a Playwright page: evaluation in the page, key presses, frames and screenshots
// in device pixels, and the requests the fake API recorded.
import type { CDPSession, Page } from '@playwright/test';

import type { SetupConfig } from '../../src/core/types.ts';
import type { FakeApi } from './fake-api.ts';
import { type Box, type Rgb, Shot } from './pixels.ts';

// Helpers in scope of every function run in the page by Panel.call, installed before the panel
// loads: the document box of an element or rect, and a CSS colour as RGB.
declare global {
  function pageBox(target: Element | DOMRect): Box;
  function pageRgb(color: string): Rgb;
}
export const PAGE_HELPERS = `
  globalThis.pageBox = target => {
    const r = target instanceof Element ? target.getBoundingClientRect() : target;
    return { top: r.top + scrollY, bottom: r.bottom + scrollY, left: r.left + scrollX, right: r.right + scrollX };
  };
  globalThis.pageRgb = color => color.match(/\\d+/g).slice(0, 3).map(Number);`;

export class Panel {
  readonly page: Page;
  readonly width: number;
  readonly dpr: number;
  readonly #api: FakeApi;
  readonly #cdp: CDPSession;

  constructor(page: Page, dpr: number, api: FakeApi, cdp: CDPSession) {
    this.page = page;
    this.width = page.viewportSize()?.width ?? NaN;
    this.dpr = dpr;
    this.#api = api;
    this.#cdp = cdp;
  }

  /** PATCH commands the panel sent, in order. */
  get patches(): FakeApi['patches'] {
    return this.#api.patches;
  }

  /** Library requests (presets, schedule) the panel sent, in order. */
  get requests(): FakeApi['requests'] {
    return this.#api.requests;
  }

  /** Evaluates a JavaScript expression in the page, awaiting a promise result. */
  evaluate<T>(expression: string): Promise<T> {
    return this.page.evaluate<T>(expression);
  }

  /** Runs a self-contained function in the page with JSON arguments. */
  call<A extends unknown[], T>(fn: (...args: A) => T | Promise<T>, ...args: A): Promise<T> {
    return this.evaluate<T>(`(${fn.toString()})(...${JSON.stringify(args)})`);
  }

  /** A real key press through the browser's input pipeline, e.g. `Shift+ArrowRight`. */
  press(key: string): Promise<void> {
    return this.page.keyboard.press(key);
  }

  /** Waits for two animation frames. */
  async frame(): Promise<void> {
    await this.evaluate(
      'new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))',
    );
  }

  /**
   * A screenshot of a document region (CSS pixels) in device pixels, beyond the viewport and the
   * document if needed. It is taken over the DevTools protocol like the former CDP harness:
   * `page.screenshot` trims the clip to the viewport or document and leaves `captureBeyondViewport`
   * off for pages that fit, which the pixel checks and the snapshot hashes must not depend on.
   */
  async screenshot(clip: Box): Promise<Shot> {
    const { data } = await this.#cdp.send('Page.captureScreenshot', {
      format: 'png',
      captureBeyondViewport: true,
      clip: {
        x: clip.left,
        y: clip.top,
        width: clip.right - clip.left,
        height: clip.bottom - clip.top,
        scale: 1,
      },
    });
    return new Shot(Buffer.from(data, 'base64'), this.dpr, clip);
  }

  /** The document height in CSS pixels. */
  scrollHeight(): Promise<number> {
    return this.evaluate<number>('document.documentElement.scrollHeight');
  }

  /** The setup the fake API serves (GET /api/config). */
  setupConfig(): Promise<SetupConfig> {
    return this.evaluate<SetupConfig>('fetch("/api/config").then(response => response.json())');
  }

  /** Waits until the panel has sent `count` PATCH commands in total, then for a frame. */
  async waitForPatches(count: number): Promise<void> {
    for (let attempt = 0; attempt < 100 && this.patches.length < count; attempt++) await sleep(20);
    if (this.patches.length !== count) {
      throw new Error(
        `PATCH requests: expected ${String(count)}, got ${String(this.patches.length)}`,
      );
    }
    await this.frame();
  }

  /** Waits until the panel has sent `count` library requests and reloaded the state after the last. */
  async waitForRequests(count: number): Promise<void> {
    for (let attempt = 0; attempt < 100 && this.requests.length < count; attempt++) await sleep(20);
    if (this.requests.length !== count) {
      throw new Error(
        `library requests: expected ${String(count)}, got ${String(this.requests.length)}`,
      );
    }
    await sleep(80);
    await this.frame();
  }
}

export const sleep = (ms: number): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, ms));
