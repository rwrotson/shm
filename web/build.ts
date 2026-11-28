// Builds the panel into web/dist/: style.css (the @import list of web/style.css inlined, in cascade order),
// main.js (deno bundle) and index.html, whose asset URLs carry a content hash so a browser never keeps
// a stale file. `deno task build` runs it once; web/dev.ts runs its steps on every change.
const WEB = new URL("./", import.meta.url);
const DIST = new URL("dist/", WEB);
const IMPORT = /^@import\s+"([^"]+)";\s*$/gm;
// The page's assets: published path → built or source file.
const ASSETS: Record<string, URL> = {
  "main.js": new URL("main.js", DIST),
  "style.css": new URL("style.css", DIST),
  "mark.svg": new URL("mark.svg", WEB),
};

async function inline(url: URL, seen: Set<string>): Promise<string> {
  if (seen.has(url.href)) throw new Error(`${url.pathname} is imported twice`);
  seen.add(url.href);
  const source = await Deno.readTextFile(url);
  const parts: string[] = [];
  let last = 0;
  for (const match of source.matchAll(IMPORT)) {
    parts.push(source.slice(last, match.index));
    parts.push(await inline(new URL(match[1], url), seen));
    last = match.index + match[0].length;
  }
  parts.push(source.slice(last));
  return parts.join("");
}

export async function buildCss(): Promise<void> {
  const css = await inline(new URL("style.css", WEB), new Set());
  if (/@import/.test(css)) throw new Error("Unresolved @import in style.css");
  await Deno.mkdir(DIST, { recursive: true });
  await Deno.writeTextFile(new URL("style.css", DIST), css);
}

export async function buildScript(): Promise<void> {
  const output = await new Deno.Command(Deno.execPath(), {
    args: ["bundle", "--quiet", "--platform", "browser", new URL("main.ts", WEB).pathname, "-o", new URL("main.js", DIST).pathname],
    stdout: "inherit",
    stderr: "inherit",
  }).output();
  if (!output.success) throw new Error("deno bundle failed");
}

async function hash(url: URL): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", await Deno.readFile(url));
  return [...new Uint8Array(digest).slice(0, 4)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

// index.html with ?v=<content hash> on every asset URL.
export async function buildIndex(): Promise<void> {
  let html = await Deno.readTextFile(new URL("index.html", WEB));
  for (const [path, file] of Object.entries(ASSETS)) {
    const version = await hash(file);
    const before = html;
    html = html.replaceAll(`"/${path}"`, `"/${path}?v=${version}"`);
    if (html === before) throw new Error(`index.html does not reference /${path}`);
  }
  await Deno.writeTextFile(new URL("index.html", DIST), html);
}

export async function build(): Promise<void> {
  await buildCss();
  await buildScript();
  await buildIndex();
}

if (import.meta.main) await build();
