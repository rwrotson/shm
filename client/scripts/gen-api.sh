#!/bin/sh
# Generate the client types from the FastAPI contract using fixture data only.
set -eu

client=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
server="$client/../server"
output="$client/src/core/generated/schema.d.ts"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

mode=${1:-}
cd "$server"
if [ -x .venv/bin/python ]; then
  set -- .venv/bin/python
else
  set -- uv run --locked python
fi
"$@" - > "$tmp/openapi.json" <<'PY'
import json

from app.core.env import EnvSettings
from app.main import create_app
from app.runtime import Runtime
from app.services.library import Library
from tests.support.setup import SETUP

runtime = Runtime(EnvSettings(shm_demo=True), SETUP, Library(SETUP))
print(json.dumps(create_app(runtime).openapi(), sort_keys=True))
PY

cd "$client"
pnpm api:types "$tmp/openapi.json" --output "$tmp/schema.d.ts" >/dev/null
pnpm exec prettier --stdin-filepath "$output" < "$tmp/schema.d.ts" > "$tmp/formatted.d.ts"
if [ "$mode" = --check ]; then
  if ! diff -u "$output" "$tmp/formatted.d.ts"; then
    echo 'OpenAPI types are stale. Run pnpm api:gen.' >&2
    exit 1
  fi
else
  mkdir -p "$(dirname -- "$output")"
  cp "$tmp/formatted.d.ts" "$output"
fi
