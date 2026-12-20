# Local development

Run the demo and checks below from the repository root. Node and pnpm come from `client/mise.toml` (`(cd client && mise install)`). If the uv cache is blocked by a sandbox, set `UV_CACHE_DIR` to a writable directory.

## Layout

- `server/` — uv package `shm` (Python 3.14), see [Backend](server.md).
- `client/` — Vite + pnpm panel, see [Frontend](client.md).
- `config/setup.toml` — the home setup (declarative, shared by all packages); `compose.yaml` — Docker Compose; `config/mosquitto.conf` and `config/zigbee2mqtt.yaml` — the Mosquitto config and the Zigbee2MQTT sample; `server/Dockerfile`, `client/Dockerfile` and `client/nginx.conf` — the API and web images; `server/scripts/measure_drag.py` — simulates a brightness fader drag on a Zigbee scene and reports the MQTT commands and lamp read-backs (run in the API container: `docker compose exec -T api python - --scene main < server/scripts/measure_drag.py`; count `BUSY` in the Zigbee2MQTT log over the same window).

## Ports

| Port | Service |
| --- | --- |
| 8765 | `server/scripts/dev_server.py`: API in demo mode plus the built panel from `client/dist` (`--port`, `--config`) |
| 8766 | Vite dev server (`pnpm dev`), proxies `/api` and the WebSocket to 8765 (`DEV_API_PROXY_TARGET` overrides) |
| 4173 | Vite preview (`pnpm preview`) |
| 8088 | the `web` container (nginx), proxies `/api/` to the `api` container on 8000 |

## Run without hardware

```sh
(cd client && mise exec -- pnpm build)
uv run --directory server poe dev  # http://127.0.0.1:8765/
```

For a fixture config, start the API with `uv run --directory server python scripts/dev_server.py --config tests/fixtures/setup.toml`. Set `SHM_DATA` to a temporary directory to isolate the fixture library. The script also accepts `--port`.

Start Vite in a separate terminal at the repository root.

```sh
(cd client && mise exec -- pnpm dev)  # http://127.0.0.1:8766/
```

Demo mode marks every scene online and sends nothing to MQTT. Its library defaults to `data/shm-demo/library.json`. Live mode uses `data/shm/library.json`. `SHM_DATA_ROOT` changes their parent directory, and `SHM_DATA` takes precedence in either mode.

```sh
for endpoint in 8765/ 8765/api/state 8766/ 8766/api/state; do
  curl --noproxy '*' --fail --silent --show-error --output /dev/null --write-out "$endpoint %{http_code}\n" "http://127.0.0.1:$endpoint" || exit 1
done
```

## Checks

- The drag measurement supports brightness only and accepts `--field brightness`; `--part <n>` (default 1) drags that subscene (PATCH `parts.<n>`), reads `subscenes` from `/api/config` and counts the scene group, the part group `<group>_part<n>` (with 2+ parts) and the part's active lamps. It exits before sending PATCH requests if the scene is off or its MASK has no active lamps. It counts commands on the group topic and the topics of lamps active at the start of the drag. The group name defaults to the scene ID. Pass `--group <name>` when the Zigbee2MQTT group has a different name. `read_back_ok` requires a counted command during the drag or settle window and compares the target with the latest valid brightness reported after each active lamp's own read request. Reports without a numeric brightness level from 0 to 254 are ignored when checking read-back and counting distinct levels. The server check runs the HTTP and MQTT stub tests. Run them separately with `uv run --directory server poe test-measure-drag`.
- Distinct lamp brightness values count reports from the start of the drag through release, inclusive. Goal arrival uses reports from the start of the drag up to the start of read-back, excluding that endpoint.
- `uv run --directory server poe test-deploy` runs the root `tests/` with pytest: `test_compose.py` renders `docker compose config` and checks the required bind address, the LAN-only panel port, the loopback-only MQTT and Zigbee2MQTT ports and the API's data mounts and overrides (needs only the Compose CLI; skipped without `docker`). The [smoke test](#smoke-test-api-address-changes) in the same folder is skipped unless `SHM_SMOKE=1`.
- `uv sync --directory server --all-groups --locked && uv run --directory server poe check` runs Ruff format and lint checks (including `server/scripts/` and the root `tests/`), import-linter, strict mypy, pytest with a coverage floor of 90%, the drag measurement tests and `test-deploy`. To run a single test file, use `uv run --directory server pytest tests/devices/test_zones.py`.
- `(cd client && mise exec -- pnpm install && mise exec -- pnpm check)` runs Prettier, `tsc -b`, ESLint, Stylelint, knip and Vitest with coverage. From `client/`, `pnpm check:full` adds `pnpm test:e2e` (a `vite build` and all Playwright specs, including the snapshot spec; needs the system Chrome). `pnpm test:snapshot` runs only the snapshot spec; run it for every refactoring that must not change the panel. Other scripts: `dev build preview fmt fmt:check lint lint:css lint:dead typecheck test`.
- Snapshot hashes are tied to Chrome 157 (skipped on other majors); store new ones after an intended visual change with `SNAPSHOT_UPDATE=1 pnpm test:snapshot`; `SNAPSHOT_DUMP=<dir>` writes full dumps for diffing.
- Vitest's `core` cross-check against `strip.py` and the Playwright setup run Python through `uv run --project ../server` (or `server/.venv`), with the abstract `server/tests/fixtures/setup.toml`.
- The live sync tests start each demo server with `--port 0` for an OS-assigned port and a temporary `SHM_DATA` directory. The restart test reuses that assigned port and writes its changed setup into the temporary directory.
- Client checks generate the OpenAPI schema with the server Python environment. Sync the server dependencies before running `pnpm check` or `pnpm api:gen`.

## Docker

`docker compose up -d --build mosquitto api web` (demo: `SHM_DEMO=1` in `.env`, no Zigbee2MQTT). `server/Dockerfile` has two stages. The build stage runs uv: first `uv sync --locked --no-dev --no-install-project` on the lock file alone, then `uv sync --locked --no-dev --no-editable` after `server/src` is copied, so code-only changes reuse the dependency layer. The runtime stage copies only `/app/.venv` (the package is installed into it, no `src/`, no uv) and runs as the non-root user `shm` (UID/GID 10001) `uvicorn shm.main:create_app --factory` on 8000 with `--timeout-graceful-shutdown 3`, so open WebSockets don't hold `docker stop`. `client/Dockerfile` installs with pnpm (store in a BuildKit cache mount), runs only `vite build` (type checks belong to `pnpm check` and CI) and serves `dist` with `client/nginx.conf`. Each builds with its own package directory as context, so `docker build server` and `docker build client` work alone. Each package has its own `.dockerignore`: both exclude `.env` and `.env.*` (except `.env.example`); `server/.dockerignore` also excludes `.venv`, `tests`, `scripts` and caches, `client/.dockerignore` excludes `node_modules`, `dist`, test reports, `tests` and the lint/test configs the Vite build does not read. See `README.md` for setup and `.env.example` for the compose variables; server variables are in `server/.env.example`.

Health: the API image checks `/api/state` with stdlib Python, the web image fetches `/` with busybox `wget`, and Compose checks Mosquitto with `mosquitto_sub` on `$SYS/broker/uptime`. `api` and `zigbee2mqtt` start once Mosquitto is healthy; `web` waits only for the API to start, because nginx re-resolves it. `docker compose up --wait` returns when all three are healthy.

The API writes `data/shm` and `data/shm-demo` as UID 10001; on a Linux host these bind-mounted directories must belong to it (`sudo chown -R 10001:10001 data/shm data/shm-demo`, see `README.md`). Docker creates missing bind directories as root, so create and chown them before the first start.

Compose mounts `./config` read-only and binds `./data/shm` and `./data/shm-demo` separately under `/app/data` in the API container. It sets `SHM_DATA_ROOT=/app/data` so the API selects the directory for `SHM_DEMO`. An explicit `SHM_DATA` in the shell or `.env` overrides that selection. Use a container path and mount it if the override should persist across container replacement.

nginx refreshes the API address through Docker's embedded DNS (`127.0.0.11`) every five seconds. The upstream `resolve` parameter requires nginx 1.27.3 or later. `/api/` is proxied unbuffered with a 2 s connect timeout, so requests fail fast while the API restarts. Responses over 1 KB (CSS, JS, JSON, SVG) are gzipped and `server_tokens` is off. It serves `index.html` (including the SPA fallback) with `Cache-Control: no-cache` and the hashed `/assets/` files as immutable for a year; a missing asset returns 404 instead of the panel's HTML.

Image tags are pinned to the versions running on the home server (Zigbee2MQTT and Mosquitto also by digest). To upgrade, bump the tag (and digest), rebuild, and after a Zigbee2MQTT upgrade re-run `server/scripts/measure_drag.py`, because the Zigbee pacing and the raw `moveToLevelWithOnOff` command were measured against that converter version.

Set `LAN_BIND_IP` in the shell or `.env` to the host's LAN IP, or to `127.0.0.1` for local-only access. Compose rejects a missing or empty value. The address applies only to the panel on 8088. MQTT (1883, anonymous) and the Zigbee2MQTT UI (8080, no password) are published on `127.0.0.1` only, because either one can remove devices, open pairing or export the Zigbee network key; reach them from another machine with `ssh -L`. The API and Zigbee2MQTT use `mosquitto:1883` inside the Compose network. Run `docker compose config --quiet` to validate the configuration before starting services. Every service uses the json-file driver with 10 MB files and three rotated files, and the API runs uvicorn with `--no-access-log` because the panel's log already shows each command.

Compose reads `SHM_CONFIG` from the shell environment or `.env` and defaults to `/app/config/setup.toml`. The image itself sets `SHM_CONFIG` and `SHM_DATA_ROOT` to the `/app` paths, because the source-relative defaults only work from a checkout. Use a path inside the API container. For example, put `alternate.toml` in the host's `config/` directory and set `SHM_CONFIG=/app/config/alternate.toml`. Run `docker compose up -d api` to apply a variable change. After editing the contents of the selected file, run `docker compose restart api`.

### Smoke test API address changes

`tests/test_smoke.py` needs a local Docker daemon and Compose 2.24.4 or later; it runs with the server's Python environment (`websockets` is a dev dependency), without Node or curl. `poe test-deploy` also runs the fast Compose tests; add `-k smoke` to run only the smoke test.

```sh
SHM_SMOKE=1 uv run --directory server poe test-deploy
```

The test builds the repository's API and web images and starts a separate Compose project. It uses the demo API with the test fixture, temporary API data, and an assigned loopback port for nginx. It checks the panel and `/api/state` over HTTP and receives a state frame from `/api/ws`. It then recreates only the API at a second IP and checks that both API endpoints report the new instance through the same running nginx container. On failure it prints the last 50 log lines of each service; it always removes its containers, network and volumes. It runs about 15 seconds with cached images and is limited to 15 minutes.

If the default smoke subnet `172.30.250.0/24` overlaps another Docker network, set `SMOKE_SUBNET_PREFIX` to the first three octets of an unused /24.

## GitHub Actions

The [CI workflow](../../.github/workflows/ci.yml) runs directly for pull requests and is called by the release workflow on pushes to `main`. It installs locked server and client dependencies, runs `uv run --locked poe check` and `pnpm check`, and runs `poe test-deploy` with `SHM_SMOKE=1` (the Compose config tests and the Docker smoke test). After `pnpm check`, CI installs Chrome and its system dependencies with Playwright, builds the panel once, and runs `live-sync.spec.ts` and `screens.spec.ts` plus the behavioural `power.spec.ts`, `lamp-mode.spec.ts` and `setup-config.spec.ts` (DOM assertions only, no snapshot hashes or pixel metrics).

The [release workflow](../../.github/workflows/deploy.yml) waits for CI, then builds `ghcr.io/rwrotson/shm-api` and `ghcr.io/rwrotson/shm-web` from the same commit. Both images carry the full commit SHA as a tag and OCI revision label. The workflow signs each image by digest with GitHub OIDC and verifies both signatures before promoting either image to `latest`. The two tags are updated independently, so deployment consumers must verify the image pair for the same SHA.

To run the same browser checks locally with Chrome installed, run the following from the repository root. The specs start their own fixture servers.

```sh
(cd client && mise exec -- pnpm exec vite build && mise exec -- pnpm exec playwright test tests/e2e/live-sync.spec.ts tests/e2e/screens.spec.ts tests/e2e/power.spec.ts tests/e2e/lamp-mode.spec.ts tests/e2e/setup-config.spec.ts)
```

The pixel snapshot suite stays local. Run the Chrome 157 visual comparison with `pnpm test:snapshot` from `client/`.
