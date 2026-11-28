"""Local preview of the panel without hardware: the API in demo mode and the built panel on one port.

Run from the repository root after `deno task build` and `cd server && uv sync`:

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
WEB = ROOT / "web"
DIST = WEB / "dist"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--config", help="setup config (default: SHM_CONFIG or config/setup.toml)")
    args = parser.parse_args()

    for built in ("index.html", "main.js", "style.css"):
        if not (DIST / built).is_file():
            sys.exit(f"web/dist/{built} is missing: run `deno task build` first")

    import uvicorn
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    from app.core.env import load_env_settings
    from app.main import create_app
    from app.runtime import Runtime

    env = load_env_settings().model_copy(update={"shm_demo": True})
    if args.config:
        env = env.model_copy(update={"shm_config": Path(args.config).resolve()})
    app = create_app(Runtime.create(env))

    # The same files as the web image (deploy/Dockerfile.web), read from disk on every request,
    # so a new `deno task build` shows up on reload.
    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(DIST / "index.html")

    @app.get("/main.js", include_in_schema=False)
    def script() -> FileResponse:
        return FileResponse(DIST / "main.js", media_type="text/javascript")

    @app.get("/style.css", include_in_schema=False)
    def style() -> FileResponse:
        return FileResponse(DIST / "style.css", media_type="text/css")

    @app.get("/mark.svg", include_in_schema=False)
    def mark() -> FileResponse:
        return FileResponse(WEB / "mark.svg", media_type="image/svg+xml")

    app.mount("/fonts", StaticFiles(directory=WEB / "fonts"), name="fonts")

    print(f"shm panel (demo): http://{args.host}:{args.port}/", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
