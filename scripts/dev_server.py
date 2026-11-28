"""Local preview of the panel without hardware: the API in demo mode and the built panel on one port.

Run from the repository root after `pnpm build` in client/ (or use `pnpm dev` there, which proxies /api to this server) and `cd server && uv sync`:

    server/.venv/bin/python scripts/dev_server.py            # http://127.0.0.1:8765/
    server/.venv/bin/python scripts/dev_server.py --port 9000 --config server/tests/fixtures/setup.toml

Demo mode marks every scene online and sends nothing to MQTT; presets and the schedule are stored in
`data/shm/library.json` (or SHM_DATA) like on the server.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "client" / "dist"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--config", help="setup config (default: SHM_CONFIG or config/setup.toml)")
    args = parser.parse_args()

    if not (DIST / "index.html").is_file():
        sys.exit("client/dist/index.html is missing: run `pnpm build` in client/ first")

    import uvicorn
    from fastapi.staticfiles import StaticFiles

    from app.core.env import load_env_settings
    from app.main import create_app
    from app.runtime import Runtime

    env = load_env_settings().model_copy(update={"shm_demo": True})
    if args.config:
        env = env.model_copy(update={"shm_config": Path(args.config).resolve()})
    app = create_app(Runtime.create(env))

    # The built panel, read from disk on every request, so a new `pnpm build` shows up on reload.
    # Mounted last: the API routes registered by create_app() win.
    app.mount("/", StaticFiles(directory=DIST, html=True), name="panel")

    print(f"shm panel (demo): http://{args.host}:{args.port}/", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
