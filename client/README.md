# SHM panel

The local lighting panel uses TypeScript, CSS and Vite. Its production build goes to `dist/`, which nginx serves in Docker and FastAPI serves in demo mode.

From `client/`, run `mise install` and `mise exec -- pnpm install --frozen-lockfile`. Start the [demo API](../docs/agents/local-dev.md#run-without-hardware) on port 8765, then run `mise exec -- pnpm dev` and open [the Vite panel](http://127.0.0.1:8766/). Vite proxies `/api` and the WebSocket to the demo API.

Run `mise exec -- pnpm check` for static checks and unit tests. Use `mise exec -- pnpm check:full` to include Playwright and `mise exec -- pnpm build` to refresh `dist/`.

Run `mise exec -- pnpm api:gen` to refresh the TypeScript declarations after an API schema change. `pnpm check` verifies that the committed declarations match FastAPI.

See the [frontend guide](../docs/agents/client.md) for module boundaries and the [style guide](../docs/agents/styles.md) for panel design rules.
