// Tabs: separate framed boxes spread across the content with whole-pixel gaps of at least 3px, so the
// first box starts and the last one ends at the content edges and every box stays on a whole pixel.
import { markup } from './html.ts';
import { pixelText } from './pixel-label.ts';
import { onResize } from './resize.ts';

export type Tab = { name: string; label: string };

export function tabs(items: readonly Tab[], active: string, ariaLabel: string): string {
  return markup`<nav class="scene-tabs" aria-label="${ariaLabel}">${items
    .map(
      ({ name, label }) =>
        markup`<button type="button" class="scene-tab" data-screen="${name}" data-key="tab:${name}" aria-pressed="${name === active}">${pixelText(
          label,
        )}</button>`,
    )
    .join('')}</nav>`;
}

export function setActiveTab(nav: HTMLElement, name: string): void {
  nav
    .querySelectorAll<HTMLElement>('.scene-tab')
    .forEach((tab) => tab.setAttribute('aria-pressed', String(tab.dataset.screen === name)));
}

function spreadTabs(nav: HTMLElement): void {
  const items = [...nav.querySelectorAll<HTMLElement>('.scene-tab')];
  const free = Math.floor(nav.clientWidth) - items.reduce((sum, tab) => sum + tab.offsetWidth, 0);
  const gaps = items.length - 1;
  const base = Math.max(3, Math.floor(free / gaps));
  const extra = Math.max(0, free - base * gaps);
  items.forEach(
    (tab, i) => (tab.style.marginLeft = i === 0 ? '0px' : `${base + (i <= extra ? 1 : 0)}px`),
  );
}

// The tabs are observed too: their widths change when the pixel font loads, while the row's does not.
export function observeTabs(nav: HTMLElement): void {
  const spread = () => spreadTabs(nav);
  [nav, ...nav.querySelectorAll<HTMLElement>('.scene-tab')].forEach((element) =>
    onResize(element, spread),
  );
}
