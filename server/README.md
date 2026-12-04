# shm server

FastAPI service that keeps scene states, publishes Zigbee2MQTT and strip commands over MQTT,
and serves the panel's API (`/api/config`, `/api/state`, `/api/zones/…`, `/api/ws`).

```sh
uv sync --all-groups
uv run poe check                                   # format, lint, imports, mypy, tests + coverage
SHM_DEMO=1 uv run uvicorn shm.main:create_app --factory --port 8000
```

Environment variables are listed in `.env.example`. `shm.core.env.load_env_settings()` is the only
place that reads them. Set `TZ` to an IANA name such as `Europe/Moscow` for the TIME schedule.
The API resolves it at startup and exits with a configuration error if the name is invalid.
An unset or empty `TZ` uses the server's local time.

The library defaults to `data/shm/library.json` in live mode and `data/shm-demo/library.json`
in demo mode. Set `SHM_DATA_ROOT` to change the parent directory or `SHM_DATA` to select an
explicit library directory in either mode. These defaults resolve only in a checkout; the API image
sets `SHM_CONFIG=/app/config/setup.toml` and `SHM_DATA_ROOT=/app/data`.

## Modules

Imports go down `main → api → runtime → services → devices → core` (import-linter); FastAPI stays
in `api` and `main`.

| Module | Purpose |
| --- | --- |
| `main.py` | `create_app()`: the FastAPI app around a `RuntimeHost`, lifespan, error handlers |
| `api/router.py` | `/api` router of the domain routers below |
| `api/deps.py` | `RuntimeDep`, `ControllerDep`, `PanelsDep`, `PresetsDep`, `ScheduleDep`; the `Mutation…Dep` variants run the shared `X-SHM-Instance-ID` check |
| `api/exception_handlers.py` | domain errors → status and `{"detail": message}` |
| `api/models.py` | Public OpenAPI response schemas and the shared state snapshot |
| `api/config/` | `GET /api/config` |
| `api/state/` | `GET /api/state` |
| `api/zones/` | `PATCH /api/zones/{id}` |
| `api/presets/` | preset save, load and delete; `PresetSave` |
| `api/schedule/` | TIME schedule entries |
| `api/setup/` | scene create, edit, delete and order (`/api/setup/...`); `GET /api/devices` |
| `api/ws/` | `/api/ws` state stream; pings after 15 s of silence |
| `runtime.py` | `Runtime`: env, setup, library, controller, `panels`, `presets`, `schedule` and scheduler of one setup; `RuntimeHost`: the current runtime, rebuilt in place on setup edits |
| `services/controller.py` | `Controller`: scene state, device reports and scene PATCH; owns `panels` and `bridge` |
| `services/panels.py` | `PanelHub`: instance ID, state sequence, state message and coalescing WebSocket mailboxes |
| `services/zigbee_bridge.py` | `ZigbeeBridge`: bridge online flag, group and device lists, Zigbee group readiness |
| `services/setup_editor.py` | setup edits from the panel, validated by `parse_setup` |
| `services/presets.py` | `PresetService`: save, clear and load preset slots |
| `services/schedule.py` | `ScheduleService`: add, replace and delete TIME entries |
| `services/mqtt/transport.py` | `MqttTransport`: facade the controller uses; owns the shared broadcast window |
| `services/mqtt/connection.py` | `MqttConnection`: Paho client, subscriptions, events handed to asyncio, `publish`; `paho_client` |
| `services/mqtt/scene_sender.py` | `SceneSender`: one scene's command cache, pacing, settle and sender task; `SceneSend` |
| `services/mqtt/lamp_off.py` | `LampOffQueue`: CONF OFF publishing and retries |
| `services/mqtt/callbacks.py` | `MqttCallbacks` and `LampOffErrors` exchanged with the controller |
| `services/library.py` | `Library.open(setup, directory)`: presets, schedule and disabled devices in `library.json` (`ConfigError` for an unreadable file); `due_entries` |
| `services/library_models.py` | frozen dataclasses `Preset`, `ScheduleEntry`, `EntryFields`, `Creation` and the actions, with `from_json`/`to_json` and the input parsers |
| `services/scheduler.py` | runs due schedule entries every 15 s in `TZ` through `PresetService` and the controller |
| `services/pacing.py` | Zigbee broadcast window and `plan_send`: when a scene's next command may go out |
| `devices/zones.py` | `ZoneState`, `ZonePatch`, patch and report rules, MASK and disabled lamps |
| `devices/adapters.py` | Zigbee group and strip MQTT adapters |
| `devices/raw_levels.py` | pending raw brightness level per topic (`RawLevels`) |
| `devices/strip.py` | strip command, frame rendering and current estimate |
| `core/config.py` | `config/setup.toml` seed parser, `setup.json` (`load_setup`, `save_setup`) and `ConfigError` |
| `core/env.py` | `EnvSettings`, `load_env_settings()` |
| `core/effects.py` | the `Effect` type shared by reports, PATCH and scene state |
| `core/files.py` | `atomic_write_json`: fsynced temporary file, replace, fsynced directory |
| `core/errors.py` | `ShmError` and its HTTP-mapped subclasses (`NotFoundError`, `InvalidInputError`, …) |
| `core/logs.py` | `configure_logging` (one INFO stream handler on `shm`, called by `create_app`) and `get_logger` |
| `core/mqtt_topics.py` | MQTT topic builders shared by setup validation and the transport |

Tests live in `tests/{api,services,devices,core}` and use the abstract `tests/fixtures/setup.toml`,
never the home config.
