# SHM Lights

Local, open-source home lighting system controlled from one responsive web panel (`shm`). Low latency is the main priority.

- Check Git status before editing and preserve existing changes. Keep secrets, local `.env` files, `data/`, `.idea/`, `node_modules/`, `dist/` and reports untracked. Never put credentials, VPN private keys, preshared keys, Wi-Fi passwords, Zigbee network keys or device local keys in any file, including these guides.
- The user's hardware, decisions and current progress are recorded in [Hardware](docs/agents/hardware.md). Keep that guide (and the guide of the area you change) current when the implementation or hardware state changes.

## Where to find instructions

Before editing, read every guide that applies.

- Work in `client/` (the panel) → [Frontend](docs/agents/client.md) and the visual rules in [Styles](docs/agents/styles.md).
- Work in `server/`, including tests, `config/setup.toml`, the API, adapters, presets or the schedule → [Backend](docs/agents/server.md).
- Work in `pi/` (the Raspberry Pi strip agent) → [Pi agent](docs/agents/pi.md).
- Hardware, wiring, power supply, WT32-ETH01/WLED, Zigbee gateway and bulbs → [Hardware](docs/agents/hardware.md).
- Work on `scripts/`, `deploy/`, `compose.yaml`, ports or local checks → [Local development](docs/agents/local-dev.md).

## Local verification

- Keep the demo FastAPI server (`server/scripts/dev_server.py`, serving `client/dist`) on port 8765 and Vite on 8766. Inspect frontend changes in Vite, which proxies `/api` and `/api/ws` to 8765. The preview server (`pnpm preview`) uses 4173.
- Restart the API server after backend changes; run `pnpm build` in `client/` to refresh the panel it serves on 8765.
- Before reporting a change complete, run the checks of the areas you touched (`uv run poe check` in `server/` and `pi/`, `pnpm check` in `client/`, plus `pnpm check:full` for visual changes) and confirm HTTP 200 on `:8765/`, `:8765/api/state`, `:8766/` and `:8766/api/state`. Commands are in [Local development](docs/agents/local-dev.md).

## Commits

After each significant, verified change, commit with a one-line English Conventional Commit message. The user lets Claude create commits; never push unless asked.
