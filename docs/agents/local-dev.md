# Local development

Run the demo and checks below from the repository root. Node and pnpm come from `client/mise.toml` (`(cd client && mise install)`). If the uv cache is blocked by a sandbox, set `UV_CACHE_DIR` to a writable directory.

## Layout

- `server/` — uv package `shm` (Python 3.14), see [Backend](server.md).
- `client/` — Vite + pnpm panel, see [Frontend](client.md).
- `config/setup.toml` — the home setup (declarative, shared by all packages); `compose.yaml` and `deploy/` — Docker Compose, nginx, Mosquitto and Zigbee2MQTT; `scripts/probe_gateway.py` — read-only probe of the old ZY-GO2 gateway (`python3 scripts/probe_gateway.py 192.168.1.10`); `scripts/measure_drag.py` — simulates a brightness fader drag on a Zigbee scene and reports the MQTT commands and lamp read-backs (run in the API container: `docker compose exec -T api python - --scene main < scripts/measure_drag.py`; count `BUSY` in the Zigbee2MQTT log over the same window).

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

- The drag measurement supports brightness only and accepts `--field brightness`. It exits before sending PATCH requests if the scene is off or its MASK has no active lamps. It counts commands on the group topic and the topics of lamps active at the start of the drag. The group name defaults to the scene ID. Pass `--group <name>` when the Zigbee2MQTT group has a different name. `read_back_ok` requires a counted command during the drag or settle window and compares the target with the latest valid brightness reported after each active lamp's own read request. Reports without a numeric brightness level from 0 to 254 are ignored when checking read-back and counting distinct levels. The server check runs the HTTP and MQTT stub tests. Run them separately with `uv run --directory server poe test-measure-drag`.
- Run `python3 -m unittest discover -s scripts -p 'test_compose.py'` to check the required Compose bind address and the API's data mounts and overrides. The tests require only the Compose CLI.
- `uv sync --directory server --all-groups --locked && uv run --directory server poe check` runs Ruff format and lint checks (including `server/scripts/`), import-linter, strict mypy and pytest with a coverage floor of 90%. To run a single test file, use `uv run --directory server pytest tests/devices/test_zones.py`.
- `(cd client && mise exec -- pnpm install && mise exec -- pnpm check)` runs Prettier, `tsc -b`, ESLint, Stylelint, knip and Vitest with coverage. From `client/`, `pnpm check:full` adds `pnpm test:e2e` (a `vite build` and all Playwright specs, including the snapshot spec; needs the system Chrome). `pnpm test:snapshot` runs only the snapshot spec; run it for every refactoring that must not change the panel. Other scripts: `dev build preview fmt fmt:check lint lint:css lint:dead typecheck test`.
- Snapshot hashes are tied to Chrome 157 (skipped on other majors); store new ones after an intended visual change with `SNAPSHOT_UPDATE=1 pnpm test:snapshot`; `SNAPSHOT_DUMP=<dir>` writes full dumps for diffing.
- Vitest's `core` cross-check against `strip.py` and the Playwright setup run Python through `uv run --project ../server` (or `server/.venv`), with the abstract `server/tests/fixtures/setup.toml`.
- The live sync tests start each demo server with `--port 0` for an OS-assigned port and a temporary `SHM_DATA` directory. The restart test reuses that assigned port and writes its changed setup into the temporary directory.
- Client checks generate the OpenAPI schema with the server Python environment. Sync the server dependencies before running `pnpm check` or `pnpm api:gen`.

## Docker

`docker compose up -d --build mosquitto api web` (demo: `SHM_DEMO=1` in `.env`, no Zigbee2MQTT). `deploy/Dockerfile.api` builds `server/` with uv (`uv sync --locked --no-dev`) and runs `uvicorn shm.main:create_app --factory` on 8000; `deploy/Dockerfile.web` builds `client/` with pnpm and serves `dist` with `deploy/nginx.conf`. Both build with the repository root as context. `.dockerignore` excludes `.venv`, `node_modules`, `dist` and `data`. It excludes `.env` and `.env.*` at every directory depth, with an exception for `.env.example`. See `README.md` for setup and `.env.example` for the compose variables; server variables are in `server/.env.example`.

Compose mounts `./config` read-only and binds `./data/shm` and `./data/shm-demo` separately under `/app/data` in the API container. It sets `SHM_DATA_ROOT=/app/data` so the API selects the directory for `SHM_DEMO`. An explicit `SHM_DATA` in the shell or `.env` overrides that selection. Use a container path and mount it if the override should persist across container replacement.

nginx refreshes the API address through Docker's embedded DNS (`127.0.0.11`) every five seconds. The upstream `resolve` parameter requires nginx 1.27.3 or later.

Set `LAN_BIND_IP` in the shell or `.env` to the host's LAN IP, or to `127.0.0.1` for local-only access. Compose rejects a missing or empty value. The address applies to MQTT on 1883, Zigbee2MQTT on 8080 and the panel on 8088. Run `docker compose config --quiet` to validate the configuration before starting services.

Compose reads `SHM_CONFIG` from the shell environment or `.env` and defaults to `/app/config/setup.toml`. Use a path inside the API container. For example, put `alternate.toml` in the host's `config/` directory and set `SHM_CONFIG=/app/config/alternate.toml`. Run `docker compose up -d api` to apply a variable change. After editing the contents of the selected file, run `docker compose restart api`.

### Smoke test API address changes

Run from the repository root with a local Docker context, Compose 2.24.4 or later and the client Node version. The test publishes nginx on an assigned loopback port and uses the demo API with fixture config and temporary data. If `172.30.250.0/24` overlaps a local Docker network, change the subnet and both API addresses together.

```sh
(
  set -eu
  smoke_dir=$(mktemp -d)
  export LAN_BIND_IP=127.0.0.1 ZIGBEE_SERIAL_PORT=/dev/null SHM_DEMO=1 SHM_DATA=
  export SMOKE_API_IP=172.30.250.10

  compose() {
    docker compose --env-file /dev/null -p "shm-dns-$$" \
      -f compose.yaml -f "$smoke_dir/compose.yaml" "$@"
  }
  trap 'compose down --volumes; rm -rf "$smoke_dir"' EXIT

  cat > "$smoke_dir/compose.yaml" <<'YAML'
services:
  mosquitto:
    ports: !reset []
  api:
    volumes: !override
      - ./server/tests/fixtures/setup.toml:/app/config/setup.toml:ro
    tmpfs:
      - /app/data/shm-demo
    networks:
      default:
        ipv4_address: ${SMOKE_API_IP}
  web:
    ports: !override
      - "127.0.0.1::80"
networks:
  default:
    ipam:
      config:
        - subnet: 172.30.250.0/24
YAML

  compose config --quiet
  compose build --pull api web
  compose up -d mosquitto api web
  compose exec -T web nginx -t
  smoke_addr=$(compose port web 80)

  check_proxy() {
    curl --noproxy '*' -fsS --retry 20 --retry-connrefused --retry-delay 1 \
      --max-time 2 -o /dev/null -w 'HTTP %{http_code}\n' "http://$smoke_addr/api/state?smoke=1"
    node --input-type=module - "ws://$smoke_addr/api/ws" <<'JS'
import assert from 'node:assert/strict';

const socket = new WebSocket(process.argv[2]);
const timeout = setTimeout(() => { throw new Error('No WebSocket state received'); }, 5000);
socket.addEventListener('error', () => { throw new Error('WebSocket connection failed'); });
socket.addEventListener('message', ({ data }) => {
  assert.equal(JSON.parse(data).type, 'state');
  clearTimeout(timeout);
  socket.close();
  console.log('WebSocket state received');
}, { once: true });
JS
  }

  api_ip() {
    docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$(compose ps -q api)"
  }
  web_start() {
    docker inspect --format '{{.Id}} {{.State.StartedAt}}' "$(compose ps -q web)"
  }

  check_proxy
  before=$(api_ip)
  test "$before" = "$SMOKE_API_IP"
  web=$(web_start)
  export SMOKE_API_IP=172.30.250.11
  compose up -d --no-deps --force-recreate api
  after=$(api_ip)
  test "$after" = "$SMOKE_API_IP"
  printf 'API address changed from %s to %s\n' "$before" "$after"
  check_proxy
  test "$(web_start)" = "$web"
)
```

Verification on 2026-12-01 validated the base Compose config and the smoke override at both addresses. The live test was blocked because the local Docker Desktop daemon returned HTTP 503 with `Docker Desktop is unable to start`.
