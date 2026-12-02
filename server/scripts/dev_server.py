"""Serve the built panel and demo API on one port without hardware.

Run from server/ after `pnpm build` in client/. Vite's `pnpm dev` proxies /api to this server.

    uv run poe dev  # http://127.0.0.1:8765/
    uv run python scripts/dev_server.py --port 9000 --config tests/fixtures/setup.toml

Demo mode marks every scene online and sends nothing to MQTT; presets and the schedule are stored in
`data/shm-demo/library.json` by default, with the same overrides as the API server.
"""

import argparse
import sys
from pathlib import Path

import uvicorn
from fastapi.staticfiles import StaticFiles

from shm.core.env import load_env_settings
from shm.main import create_app
from shm.runtime import Runtime

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "client" / "dist"


def main() -> None:
    """Run the demo server with the requested bind address and setup."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--config", help="setup config (default: SHM_CONFIG or config/setup.toml)")
    args = parser.parse_args()

    if not (DIST / "index.html").is_file():
        sys.exit("client/dist/index.html is missing: run `pnpm build` in client/ first")

    env = load_env_settings().model_copy(update={"shm_demo": True})
    if args.config:
        env = env.model_copy(update={"shm_config": Path(args.config).resolve()})
    app = create_app(Runtime.create(env))

    # The built panel, read from disk on every request, so a new `pnpm build` shows up on reload.
    # Mounted last: the API routes registered by create_app() win.
    app.mount("/", StaticFiles(directory=DIST, html=True), name="panel")

    config = uvicorn.Config(app, host=args.host, port=args.port, log_level="warning")
    server = uvicorn.Server(config)
    with server.config.bind_socket() as listener:
        # Live tests read this line to discover the port when it is assigned by the OS.
        print(f"shm panel (demo): http://{args.host}:{listener.getsockname()[1]}/", flush=True)  # noqa: T201
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
