# Local development

Run commands from the package directory they belong to. Node and pnpm come from `client/mise.toml` (`mise install`; prefix with `mise exec --` when mise is not activated). If the uv cache is blocked by a sandbox, set `UV_CACHE_DIR` to a writable directory.

## Layout

- `server/` — uv package `shm` (Python 3.14), see [Backend](server.md).
- `client/` — Vite + pnpm panel, see [Frontend](client.md).
- `config/setup.toml` — the home setup (declarative, shared by all packages); `compose.yaml` and `deploy/` — Docker Compose, nginx, Mosquitto and Zigbee2MQTT; `scripts/probe_gateway.py` — read-only probe of the old ZY-GO2 gateway (`python3 scripts/probe_gateway.py 192.168.1.10`); `scripts/measure_drag.py` — simulates a fader drag on a Zigbee scene and reports the MQTT commands and lamp read-backs (run in the API container: `docker compose exec -T api python - --scene main < scripts/measure_drag.py`; count `BUSY` in the Zigbee2MQTT log over the same window).

## Ports

| Port | Service |
| --- | --- |
| 8765 | `server/scripts/dev_server.py`: API in demo mode plus the built panel from `client/dist` (`--port`, `--config`) |
| 8766 | Vite dev server (`pnpm dev`), proxies `/api` and the WebSocket to 8765 (`DEV_API_PROXY_TARGET` overrides) |
| 4173 | Vite preview (`pnpm preview`) |
| 8088 | the `web` container (nginx), proxies `/api/` to the `api` container on 8000 |

## Run without hardware

```sh
cd client && pnpm build                 # once, for the panel on 8765
cd server && uv sync && uv run poe dev  # http://127.0.0.1:8765/ ; --port, --config tests/fixtures/setup.toml via `uv run python scripts/dev_server.py`
cd client && pnpm dev                   # http://127.0.0.1:8766/
```

Demo mode marks every scene online and sends nothing to MQTT; presets and the schedule are stored in `data/shm/library.json` (`SHM_DATA`).

```sh
for endpoint in 8765/ 8765/api/state 8766/ 8766/api/state; do
  curl --noproxy '*' --fail --silent --show-error --output /dev/null --write-out "$endpoint %{http_code}\n" "http://127.0.0.1:$endpoint" || exit 1
done
```

## Checks

- `cd server && uv sync --all-groups --locked && uv run poe check` — ruff format check, ruff, import-linter, mypy (strict), pytest with a coverage floor of 90 %. Single test file: `uv run pytest tests/devices/test_zones.py`.
- `cd client && pnpm install && pnpm check` — Prettier, `tsc -b`, ESLint, Stylelint, knip, Vitest with coverage. `pnpm check:full` adds `pnpm test:e2e` (a `vite build` and all Playwright specs, including the snapshot spec; needs the system Chrome). `pnpm test:snapshot` runs only the snapshot spec; run it for every refactoring that must not change the panel. Other scripts: `dev build preview fmt fmt:check lint lint:css lint:dead typecheck test`.
- Snapshot hashes are tied to Chrome 157 (skipped on other majors); store new ones after an intended visual change with `SNAPSHOT_UPDATE=1 pnpm test:snapshot`; `SNAPSHOT_DUMP=<dir>` writes full dumps for diffing.
- Vitest's `core` cross-check against `strip.py` and the Playwright setup run Python through `uv run --project ../server` (or `server/.venv`), with the abstract `server/tests/fixtures/setup.toml`.
- The live sync tests start each demo server with `--port 0` for an OS-assigned port and a temporary `SHM_DATA` directory. The restart test reuses that assigned port and writes its changed setup into the temporary directory.
- Client checks generate the OpenAPI schema with the server Python environment. Sync the server dependencies before running `pnpm check` or `pnpm api:gen`.

## Docker

`docker compose up -d --build mosquitto api web` (demo: `SHM_DEMO=1` in `.env`, no Zigbee2MQTT). `deploy/Dockerfile.api` builds `server/` with uv (`uv sync --locked --no-dev`) and runs `uvicorn shm.main:create_app --factory` on 8000; `deploy/Dockerfile.web` builds `client/` with pnpm and serves `dist` with `deploy/nginx.conf`. Both build with the repository root as context; `.dockerignore` keeps `.venv`, `node_modules`, `dist`, `data` and `.env` out. Compose mounts `./config` read-only and `./data/shm` into the API (`SHM_CONFIG`, `SHM_DATA`, `TZ`). See `README.md` for setup and `.env.example` for the compose variables; server variables are in `server/.env.example`.
