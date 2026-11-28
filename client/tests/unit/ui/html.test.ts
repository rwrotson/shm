// src/ui/html.ts: values inside attribute quotes are escaped, markup between tags is kept.
import { expect, it } from 'vitest';

import { escapeHtml, markup, text } from '../../../src/ui/html.ts';
import { rowButton } from '../../../src/ui/list-row.ts';
import { pixelText } from '../../../src/ui/pixel-label.ts';

const NAME = `LAMP "A" <B> & C`;

it('escapes attribute values in markup, not content markup', () => {
  expect(
    markup`<span class="${'a b'}" aria-label="${NAME}">${pixelText('ON')}</span>`,
    'attribute and content',
  ).toBe(
    `<span class="a b" aria-label="LAMP &quot;A&quot; &lt;B&gt; &amp; C"><span class="pixel-label">ON</span></span>`,
  );
  expect(markup`<i>${text(NAME)}</i>`, 'text() escapes content').toBe(
    `<i>LAMP &quot;A&quot; &lt;B&gt; &amp; C</i>`,
  );
  expect(markup`<b data-x='${"<'"}'>${['<i>', '</i>']}</b>`, 'single quotes, arrays').toBe(
    `<b data-x='&lt;&#39;'><i></i></b>`,
  );
});

it('keeps a value between attributes as markup', () => {
  expect(markup`<input${' disabled'} value="${1}">`, 'attribute list').toBe(
    `<input disabled value="1">`,
  );
});

it('leaves plain values unchanged', () => {
  const plain = ['slot:1', '#ff8000', '12.5', 'main_1'];
  for (const value of plain) {
    expect(markup`<a data-v="${value}">${value}</a>`, value).toBe(
      `<a data-v="${value}">${value}</a>`,
    );
  }
  expect(escapeHtml('a&b'), 'ampersand').toBe('a&amp;b');
});

it('escapes the data attributes of rowButton', () => {
  const button = rowButton({
    className: 'list-row',
    key: 'device:0',
    action: 'device',
    attrs: { 'data-device': NAME },
    content: '',
  });
  expect(button).toContain(`data-device="LAMP &quot;A&quot; &lt;B&gt; &amp; C"`);
});
