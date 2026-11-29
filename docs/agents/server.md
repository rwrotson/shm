# Backend (`server/`)

uv package `shm` (Python 3.14, FastAPI). The module map is in `server/README.md`; imports go down `main → api → runtime → services → devices → core` (import-linter), and FastAPI stays in `api` and `main`. Environment variables are listed in `server/.env.example` and read only by `app.core.env.load_env_settings()`. Check with `uv run poe check` (coverage floor 90).

## Config, not code

- The setup of this home is configuration: `config/setup.toml` (TOML, read by `server/src/app/core/config.py`; `SHM_CONFIG` overrides the path; compose mounts `./config` into the API) declares the scenes in panel order (at most 9: id, name, kind, Zigbee `lamps`/`group` or strip `strips`/`topic`/`current_limit_ma`) and the `[psu]` (rating, meter max, fed strip scenes).
- The code knows only the kinds `strip` (effects, Velocity, current estimate) and `zigbee` (MASK). Never hard-code scene IDs, names, topics, lamp counts, LED counts or current limits in code: the user asked for an abstract, declarative app. Effects, parameters and shortcuts are program features and stay in code.
- Scenes (2026-10-05, `config/setup.toml`): Line (`line`), Garland (`garland`), Main (`main`, living room), Dining (`dining`, kitchen), WC (`wc`, bathroom).
- Tests use the abstract `server/tests/fixtures/setup.toml` (same shape: 2 strips, Zigbee 5/3/3), never the user's config. `server/tests/core/test_config.py` checks validation and that the Zigbee2MQTT sample groups (`deploy/zigbee2mqtt/configuration.yaml`) match the config.

## API and adapters

- `server/src/app/api/` exposes `GET /api/config` (`Setup.public()`: scenes and psu for the panels), `GET /api/state`, `PATCH /api/zones/{id}` and `/api/ws`, plus the preset and schedule routes.
- `devices/zones.py` builds zone states from the setup (`initial_zones(setup)`); `devices/adapters.py` builds the transport adapters (`build_adapters(setup)`). Adapters declare their topics, state topic, effects support, flush delay, QoS and retain.
- Zigbee scenes publish to Zigbee2MQTT group topics. Strip scenes publish one command for all their strips to `<topic>/set` (default `shm/strip/<id>`); the Pi agent (`python -m shm_pi.agent --scene line`, see [Pi agent](pi.md)) takes topics, LED count and current limit from its scene. Garland has no hardware consumer yet.
- A JSON `effect: null` clears a dynamic effect and renders a steady color. Do not add per-strip adjustment controls to the Garland card; the user asked to remove them.
- While a Zigbee scene is commanded lamp by lamp (`ZigbeeGroupAdapter.per_lamp`), the group's reported `state` does not change the scene's power: Zigbee2MQTT handles the lamp commands concurrently, so the group passes through OFF during a mask change.
- Zigbee white: at saturation 0 a Zigbee scene sends `color_temp` instead of `color`, so the lamps use their white LEDs; hue then selects the temperature, linear in mired from 500 (warmest) at hue 0 to 153 (coolest) at MIDI position 127 (`color_temp` in `devices/adapters.py`; the panel's `whiteMired` in `client/src/core/color.ts` mirrors it). Strips are unaffected.
- Zigbee scenes have `active` (lit devices, default all, validated by `normalize_active`); `ZigbeeGroupAdapter.messages` sends one group command when all are lit or the scene is off, otherwise one command per lamp (`zigbee2mqtt/<device>/set`, OFF for masked lamps), so bulbs must use their `lamps` names as Zigbee2MQTT friendly names.
- The API stores finite float values in the original native units (hue 0–360, others 0–100) and still accepts legacy integer requests; the Pi strip command accepts floats, while Zigbee brightness is quantized only for its device payload. Preserve current physical defaults. Numeric controls display MIDI positions 0–127 (see [Frontend](client.md)); hue position maps to degrees by `position * 360 / 128`, saturation, brightness and Velocity by `position * 100 / 127`.
- Changing a parameter or the effect of an off scene never switches it on (the PATCH carries no `power`); only power, presets and the schedule change power.
- The former API and MQTT field `speed` is now `velocity`; deploy the API, panel and Pi agent together. The Pi agent rejects old retained MQTT commands containing `speed` and waits for a new command.

## Library and schedule

The server keeps presets, schedule and disabled devices in `server/src/app/services/library.py` (`data/shm/library.json`, `SHM_DATA`), sends them as `library` in the state message and runs the schedule every 15 s in the server's `TZ` (`services/scheduler.py`, `due_entries`, at most once per entry and minute). Presets are numbered slots 1–8 with an optional name; the schedule has up to 6 entries (time, days, action `>slot` or OFF, paused or not); disabled Zigbee lamps get no commands and are excluded from group commands and MASK. Entries for scenes or devices missing from the config are dropped at start.

## Deploy

`compose.yaml` contains Mosquitto, Zigbee2MQTT, API and web services (see [Local development](local-dev.md#docker)). `deploy/zigbee2mqtt/configuration.yaml` sets `serial.adapter: ember` for the SONOFF ZBDongle-E in use, generates the network key and PAN IDs on first start, and assumes USB serial passthrough. Bulbs will need pairing to the new Zigbee network and assignment to the `main`, `dining` and `wc` groups ([Hardware](hardware.md)).

## README

`README.md` describes the prototype and deployment. WLED integration is **not yet implemented** in this repository; update code and README together when it is built.
