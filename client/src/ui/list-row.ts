// Screen list rows: 20px framed rows with pixel-label cells, as the scene number box.
import { escapeHtml, markup } from './html.ts';
import { pixelText } from './pixel-label.ts';

// A line of one row and its side buttons, 3px apart.
export const rowLine = (content: string, extraClass = ''): string =>
  markup`<div class="row-line${extraClass ? ` ${extraClass}` : ''}">${content}</div>`;

// A label cell: row-index, row-name, row-value or row-time.
export const rowCell = (kind: string, text: string): string =>
  markup`<span class="${kind}">${pixelText(text)}</span>`;

export type RowButton = {
  className: string;
  key: string;
  action: string;
  // Further attributes, in order.
  attrs?: Record<string, string | number | boolean>;
  disabled?: boolean;
  content: string;
};

// Every screen button: keyboard navigation finds it by data-key, the click handler by data-action.
export function rowButton({
  className,
  key,
  action,
  attrs = {},
  disabled = false,
  content,
}: RowButton): string {
  const extra = Object.entries(attrs)
    .map(([name, value]) => ` ${name}="${escapeHtml(String(value))}"`)
    .join('');
  return markup`<button type="button" class="${className}" data-key="${key}" data-action="${action}"${extra}${disabled ? ' disabled' : ''}>${content}</button>`;
}

// A 10px colour square on the caps rows.
export const swatch = (color: string): string =>
  markup`<span class="row-swatch" style="--swatch: ${color}" aria-hidden="true"></span>`;

export const hint = (text: string): string =>
  markup`<div class="screen-hint">${pixelText(text)}</div>`;
export const heading = (text: string): string =>
  markup`<div class="screen-heading">${pixelText(text)}</div>`;
