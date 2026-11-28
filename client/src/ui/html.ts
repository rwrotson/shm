// Markup templates. markup`…` escapes every value that sits inside an attribute's quotes; a value
// between tags (or between attributes) is markup — another template, a pixel label — and goes in as
// it is, so text from data goes through text() or pixelText(). Whether a value is inside quotes
// depends only on the template's static parts, so it is worked out once per template. (The tag is not
// called `html`: deno fmt would reformat such templates as HTML and change the output.)

export const escapeHtml = (value: string): string =>
  value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');

// Plain text in content position.
export const text = (value: string): string => escapeHtml(value);

const quoted = new WeakMap<TemplateStringsArray, boolean[]>();

function quotedValues(strings: TemplateStringsArray): boolean[] {
  let inTag = false;
  let quote: string | null = null;
  const result: boolean[] = [];
  for (const part of strings.slice(0, -1)) {
    for (const character of part) {
      if (quote) {
        if (character === quote) quote = null;
      } else if (inTag) {
        if (character === '"' || character === "'") quote = character;
        else if (character === '>') inTag = false;
      } else if (character === '<') inTag = true;
    }
    result.push(quote !== null);
  }
  return result;
}

export function markup(strings: TemplateStringsArray, ...values: unknown[]): string {
  let inQuotes = quoted.get(strings);
  if (!inQuotes) quoted.set(strings, (inQuotes = quotedValues(strings)));
  let result = strings[0];
  values.forEach((value, i) => {
    const part = Array.isArray(value) ? value.join('') : String(value);
    result += (inQuotes[i] ? escapeHtml(part) : part) + strings[i + 1];
  });
  return result;
}
