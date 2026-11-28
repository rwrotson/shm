// Unit tests for web/ui/html.ts: values inside attribute quotes are escaped, markup between tags is kept.
import { assertEquals } from "./assert.ts";
import { escapeHtml, markup, text } from "../src/ui/html.ts";
import { rowButton } from "../src/ui/list-row.ts";
import { pixelText } from "../src/ui/pixel-label.ts";

const NAME = `LAMP "A" <B> & C`;

Deno.test("markup: attribute values are escaped, content markup is not", () => {
  assertEquals(
    markup`<span class="${"a b"}" aria-label="${NAME}">${pixelText("ON")}</span>`,
    `<span class="a b" aria-label="LAMP &quot;A&quot; &lt;B&gt; &amp; C"><span class="pixel-label">ON</span></span>`,
    "attribute and content",
  );
  assertEquals(markup`<i>${text(NAME)}</i>`, `<i>LAMP &quot;A&quot; &lt;B&gt; &amp; C</i>`, "text() escapes content");
  assertEquals(markup`<b data-x='${"<'"}'>${["<i>", "</i>"]}</b>`, `<b data-x='&lt;&#39;'><i></i></b>`, "single quotes, arrays");
});

Deno.test("markup: a value between attributes is markup", () => {
  assertEquals(markup`<input${" disabled"} value="${1}">`, `<input disabled value="1">`, "attribute list");
});

Deno.test("markup: unchanged output for plain values", () => {
  const plain = ["slot:1", "#ff8000", "12.5", "main_1"];
  for (const value of plain) assertEquals(markup`<a data-v="${value}">${value}</a>`, `<a data-v="${value}">${value}</a>`, value);
  assertEquals(escapeHtml("a&b"), "a&amp;b", "ampersand");
});

Deno.test("rowButton: data attributes are escaped", () => {
  const button = rowButton({ className: "list-row", key: "device:0", action: "device", attrs: { "data-device": NAME }, content: "" });
  assertEquals(button.includes(`data-device="LAMP &quot;A&quot; &lt;B&gt; &amp; C"`), true, button);
});
