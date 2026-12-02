#!/bin/sh
set -eu

cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"

docker_host=${DOCKER_HOST:-}
if [ -z "$docker_host" ] || [ -n "${DOCKER_CONTEXT:-}" ]; then
  docker_host=$(docker context inspect "$(docker context show)" --format '{{.Endpoints.docker.Host}}')
fi
case "$docker_host" in
  unix://*) ;;
  *) echo 'The smoke test requires a local Docker socket.' >&2; exit 1 ;;
esac
if ! ping=$(curl --noproxy '*' --unix-socket "${docker_host#unix://}" \
  --max-time 5 --fail-with-body --silent --show-error http://localhost/_ping); then
  printf 'Docker daemon at %s failed its health check: %s\n' "$docker_host" "$ping" >&2
  exit 1
fi

smoke_dir=$(mktemp -d "${TMPDIR:-/tmp}/shm-smoke.XXXXXXXX")
project="shm-smoke-$(basename "$smoke_dir" | tr '[:upper:]' '[:lower:]' | cut -d. -f2)"
export LAN_BIND_IP=127.0.0.1 ZIGBEE_SERIAL_PORT=/dev/null SHM_DEMO=1 SHM_DATA= TZ=UTC
export SHM_CONFIG=/app/config/setup.toml
export SMOKE_SUBNET_PREFIX=${SMOKE_SUBNET_PREFIX:-172.30.250}
export SMOKE_API_IP="$SMOKE_SUBNET_PREFIX.10"

compose() {
  docker compose --env-file /dev/null -p "$project" \
    -f compose.yaml -f "$smoke_dir/compose.yaml" "$@"
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    compose logs --tail 50 mosquitto api web >&2 || :
  fi
  compose down --volumes || status=1
  rm -rf "$smoke_dir"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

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
        - subnet: ${SMOKE_SUBNET_PREFIX}.0/24
YAML

check_proxy() {
  NODE_USE_ENV_PROXY=0 node --input-type=module - "$smoke_addr" "${1:-}" <<'JS'
import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [address, previousInstance] = process.argv.slice(2);
const deadline = Date.now() + 30_000;

async function get(path) {
  const response = await fetch(`http://${address}${path}`, {
    redirect: 'error',
    signal: AbortSignal.timeout(2_000),
  });
  assert.equal(response.status, 200, `HTTP ${response.status} on ${path}`);
  return response;
}

async function websocketInstance() {
  const socket = new WebSocket(`ws://${address}/api/ws`);
  let timeout;
  try {
    return await new Promise((resolve, reject) => {
      timeout = setTimeout(() => reject(new Error('WebSocket state timed out')), 2_000);
      socket.addEventListener('error', () => reject(new Error('WebSocket connection failed')));
      socket.addEventListener('close', () => reject(new Error('WebSocket closed before sending state')));
      socket.addEventListener('message', ({ data }) => {
        try {
          const frame = JSON.parse(data);
          assert.equal(frame.type, 'state');
          resolve(frame.sync.instance_id);
        } catch (error) {
          reject(error);
        }
      }, { once: true });
    });
  } finally {
    clearTimeout(timeout);
    socket.close();
  }
}

while (true) {
  try {
    await (await get('/')).body.cancel();
    const state = await (await get('/api/state')).json();
    const instance = state.sync.instance_id;
    assert.ok(typeof instance === 'string' && instance, 'HTTP state is missing the instance ID');
    assert.notEqual(instance, previousInstance, 'nginx still serves the previous API instance');
    assert.equal(await websocketInstance(), instance, 'HTTP and WebSocket API instances differ');
    console.error('nginx served the panel and matching HTTP and WebSocket API state');
    console.log(instance);
    break;
  } catch (error) {
    if (Date.now() >= deadline) throw error;
    await delay(1_000);
  }
}
JS
}

api_ip() {
  docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$(compose ps -q api)"
}

web_start() {
  docker inspect --format '{{.Id}} {{.State.StartedAt}} {{.RestartCount}}' "$(compose ps -q web)"
}

assert_equal() {
  if [ "$1" != "$2" ]; then
    printf '%s: expected %s, got %s\n' "$3" "$2" "$1" >&2
    exit 1
  fi
}

compose config --quiet
compose build --pull api web
compose up -d mosquitto api web
compose exec -T web nginx -t
smoke_addr=$(compose port web 80)
web=$(web_start)
before=$(api_ip)
assert_equal "$before" "$SMOKE_API_IP" 'Initial API address'
instance=$(check_proxy)

export SMOKE_API_IP="$SMOKE_SUBNET_PREFIX.11"
compose up -d --no-deps --force-recreate api
after=$(api_ip)
assert_equal "$after" "$SMOKE_API_IP" 'Replacement API address'
printf 'API address changed from %s to %s\n' "$before" "$after"
check_proxy "$instance" >/dev/null
assert_equal "$(web_start)" "$web" 'nginx container identity and start'
