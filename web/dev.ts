// `deno task dev`: builds the panel, rebuilds it on every change in web/ and runs the local preview
// server (scripts/dev_server.py: the API in demo mode and web/dist/ on http://127.0.0.1:8765/).
// Extra arguments go to the server, e.g. `deno task dev --port 9000`. Reload the page after a rebuild.
import { buildCss, buildIndex, buildScript } from "./build.ts";

const WEB = new URL("./", import.meta.url);
const ROOT = new URL("../", WEB);
const DEBOUNCE_MS = 150;

async function python(): Promise<string> {
  const venv = new URL("server/.venv/bin/python", ROOT).pathname;
  try {
    await Deno.stat(venv);
    return venv;
  } catch {
    return "python3";
  }
}

// What a change needs: stylesheets only rebuild the CSS, everything else (and the first build) the script too; the page's
// asset versions always follow.
async function rebuild(paths: string[]): Promise<void> {
  const started = performance.now();
  try {
    const css = paths.length > 0 && paths.every((path) => path.endsWith(".css"));
    if (css) await buildCss();
    else {
      await buildCss();
      await buildScript();
    }
    await buildIndex();
    console.log(`rebuilt ${css ? "style.css" : "style.css, main.js"} in ${Math.round(performance.now() - started)} ms`);
  } catch (error) {
    console.error(`build failed: ${error instanceof Error ? error.message : error}`);
  }
}

await rebuild([]);
const server = new Deno.Command(await python(), {
  args: [new URL("scripts/dev_server.py", ROOT).pathname, ...Deno.args],
  cwd: ROOT.pathname,
  stdout: "inherit",
  stderr: "inherit",
}).spawn();
Deno.addSignalListener("SIGINT", () => {
  try {
    server.kill("SIGTERM");
  } catch { /* already exited */ }
  Deno.exit(0);
});

let timer = 0;
let changed: string[] = [];
const ignored = (path: string) => path.includes("/dist/") || path.includes("/tests/") || !/\.(ts|css|html|svg)$/.test(path);
for await (const event of Deno.watchFs(WEB.pathname)) {
  const paths = event.paths.filter((path) => !ignored(path));
  if (!paths.length) continue;
  changed.push(...paths);
  clearTimeout(timer);
  timer = setTimeout(() => {
    const batch = changed;
    changed = [];
    void rebuild(batch);
  }, DEBOUNCE_MS);
}
