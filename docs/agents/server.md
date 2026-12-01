# Backend (`server/`)

uv package `shm` (Python 3.14, FastAPI). The module map is in `server/README.md`; imports go down `main → api → runtime → services → devices → core` (import-linter), and FastAPI stays in `api` and `main`. Environment variables are listed in `server/.env.example` and read only by `shm.core.env.load_env_settings()`. Check from the repository root with `uv run --directory server poe check` (90% coverage floor). The Ruff format and lint tasks cover `src/`, `tests/` and `scripts/`.

## Config, not code

- The setup of this home is configuration: `config/setup.toml` (TOML, read by `server/src/shm/core/config.py`; `SHM_CONFIG` overrides the path; compose mounts `./config` into the API) declares the scenes in panel order (at most 9: id, name, kind, Zigbee `lamps`/`group` or strip `strips`/`topic`/`current_limit_ma`) and the `[psu]` (rating, meter max, fed strip scenes).
- The code knows only the kinds `strip` (effects, Velocity, current estimate) and `zigbee` (MASK). Never hard-code scene IDs, names, topics, lamp counts, LED counts or current limits in code: the user asked for an abstract, declarative app. Effects, parameters and shortcuts are program features and stay in code.
- Scenes (2026-10-05, `config/setup.toml`): Line (`line`), Garland (`garland`), Main (`main`, living room), Dining (`dining`, kitchen), WC (`wc`, bathroom).
- Tests use the abstract `server/tests/fixtures/setup.toml` (same shape: 2 strips, Zigbee 5/3/3), never the user's config. `server/tests/core/test_config.py` checks validation and that the Zigbee2MQTT sample groups (`deploy/zigbee2mqtt/configuration.yaml`) match the config.

## API and adapters

- `server/src/shm/api/` exposes `GET /api/config` (`Setup.public()`: scenes and psu for the panels), `GET /api/state`, `PATCH /api/zones/{id}` and `/api/ws`, plus the preset and schedule routes.
- `devices/zones.py` builds zone states from the setup (`initial_zones(setup)`); `devices/adapters.py` builds the transport adapters (`build_adapters(setup)`). Adapters declare their topics, state topic, effects support, QoS, retain and sending properties (`interval`, `hold`, `reports`, `settle_delay`, `quiet`, `max_transition`).
- WebSocket subscribers each queue one latest snapshot. PATCH and device senders enqueue updates without waiting for browsers; the connection closes if sending takes more than five seconds.
- HTTP state and WebSocket snapshots carry the same `sync` object. The instance ID is unique to the controller, and the sequence advances on every state publication, even without subscribers. Config and PATCH responses carry the instance ID in `X-SHM-Instance-ID` so clients can match setup and scene revisions to the correct snapshots.
- Public response models in `shm.api.models` describe the OpenAPI contract. HTTP and WebSocket tests check the serialized state against the same snapshot model. Regenerate the client types after changing the schema.

## Sending to devices

`MqttTransport` owns the Paho client and subscriptions, transfers broker events to asyncio, and manages senders, cached commands, the broadcast window and CONF OFF retries. The controller supplies current scene state and receives reports and send results through callbacks. MQTT tests inject a broker client through the transport factory.

Shutdown runs in the lifespan's `finally` block. The runtime first cancels and awaits the scheduler. The transport then disables MQTT event delivery, cancels and awaits its senders and retries, and disconnects and joins Paho's thread outside the event loop.

Low latency without losing commands (2026-11-29; measured with `scripts/measure_drag.py`, see its docstring):

- **Only changes.** The MQTT transport keeps the last payload sent to each topic (`Sent`); `adapter.commands(state, sent)` returns only what differs. Zigbee (`zigbee_changes`): power changes send the full payload (`state`, `brightness`, colour), otherwise a colour change sends only `color`/`color_temp` and a brightness change only a raw ZCL `genLevelCtrl.moveToLevelWithOnOff` through Zigbee2MQTT's generic `command` converter (`level_command`, transtime ≥ 1 because these Tuya lamps treat 0 as 1 s). The raw command skips the read of the group's state that the Tuya TS0505B converter makes after every `brightness`/`state` command (hard-coded in zigbee-herdsman-converters, no option; the user chose the raw command over an external converter). Lamps already OFF under MASK get nothing; a group command counts for every member. After an MQTT (re)connect or a failed publish the next command is complete.
- **One rate-limited sender per scene** (`MqttTransport._send`): the first change goes out at once, later ones wake it, and the latest state always goes out last. Strips keep `interval` 0.04 s.
- Fresh edits interrupt pacing waits and recalculate the commands and their cost. A MASK edit that switches a waiting group send to per-lamp commands can publish at the scene's minimum interval even when the shared broadcast window is full. The final budget check, publish and broadcast accounting run without yielding to another sender.
- **Zigbee broadcast window** (`services/pacing.py`). A group command is a broadcast; the ZBDongle-E (EmberZNet 7.4) originates at most 9 at a time and keeps each for about 10.6 s, more fail with `BUSY` (measured on channel 25). All groups share one `BroadcastWindow` of 8 over 11 s; `zigbee_broadcasts` counts a raw command or a colour as 1, power ON or `brightness` through Zigbee2MQTT as 2 (with the Tuya read), OFF as 1; lamp commands are unicast and free. `plan_send` spreads the free entries (less one reserved) evenly until the oldest frees, so a long drag updates about every 1.6 s instead of bursting and stalling; each paced command fades over the gap (`max_transition` 2 s). When the scene has been quiet for `quiet` (0.15 s, the fader released) its last change goes out at once with any free entry, the reserve included, fading at most `interval` (0.4 s).
- **Settle.** One second after a burst with raw brightness, the final brightness goes once more through Zigbee2MQTT's `brightness` key, so its cached state (which its later reports carry) is right and a dropped final value is retried. The sender keeps one pending raw level per topic. OFF, MASK and CONF changes discard corrections for topics that no longer address lit lamps, including a group topic when the scene switches to individual lamps. After the broadcast wait, the sender checks the current lit targets and desired level again before publishing.
- **Stale reports.** While a scene's sender runs and for `hold` after its last command (Zigbee 2 s, strips 0.5 s) its reports only mark health (`apply_report(..., values=False)`): they may describe an earlier command. A Zigbee brightness report that maps to the level already set keeps the precise value. Zigbee scenes leave `pending` once their commands are sent (raw commands get no report); strips still wait for a device state report.
- **External changes.** When accepted telemetry changes a scene's power or parameters, the transport clears that scene's last-sent cache. The next command uses the full payload. Held reports, equivalent values and ignored MASK power reports preserve deduplication.
- Measured on Main (5 lamps, group, channel 25): drags of 1, 3 and 8 s with 10 PATCH/s gave 0 BUSY and every lamp read back the final value; the final command left 0.06–0.27 s after release. Before: about 1 in 2 group commands failed with BUSY and the final value was often lost. Lamp-by-lamp commands were slower and less reliable than the group (10 s timeouts at 0.25–0.4 s per lamp), so groups stay the default.
- Zigbee scenes publish to Zigbee2MQTT group topics. Strip scenes publish one command for all their strips to `<topic>/set` (default `shm/strip/<id>`). The Line and Garland scenes await a WLED integration for physical control.
- A JSON `effect: null` clears a dynamic effect and renders a steady color. Do not add per-strip adjustment controls to the Garland card; the user asked to remove them.
- While a Zigbee scene is commanded lamp by lamp (`ZigbeeGroupAdapter.per_lamp`), the group's reported `state` does not change the scene's power: Zigbee2MQTT handles the lamp commands concurrently, so the group passes through OFF during a mask change.
- Zigbee white: at saturation 0 a Zigbee scene sends `color_temp` instead of `color`, so the lamps use their white LEDs; hue then selects the temperature, linear in mired from 500 (warmest) at hue 0 to 153 (coolest) at MIDI position 127 (`color_temp` in `devices/adapters.py`; the panel's `whiteMired` in `client/src/core/color.ts` mirrors it). Strips are unaffected.
- Zigbee scenes have `active` (lit devices, default all, validated by `normalize_active`); `ZigbeeGroupAdapter.messages` sends one group command when all are lit or the scene is off, otherwise one command per lamp (`zigbee2mqtt/<device>/set`, OFF for masked lamps), so bulbs must use their `lamps` names as Zigbee2MQTT friendly names.
- Group readiness requires an online Zigbee2MQTT bridge and both `bridge/groups` and `bridge/devices` lists. The controller resolves group members by IEEE address. Every enabled configured lamp must be present, and every member must resolve to a configured lamp of that scene. Configured disabled lamps may stay in the group. MQTT disconnect clears both lists.
- The API stores finite float values in the original native units (hue 0–360, others 0–100) and still accepts legacy integer requests. Zigbee brightness is quantized only for its device payload. Preserve current physical defaults. Numeric controls display MIDI positions 0–127 (see [Frontend](client.md)); hue position maps to degrees by `position * 360 / 128`, saturation, brightness and Velocity by `position * 100 / 127`.
- Changing a parameter or the effect of an off scene never switches it on (the PATCH carries no `power`); only power, presets and the schedule change power.
- The former API and MQTT field `speed` is now `velocity`.

## Library and schedule

The server keeps presets, schedule and disabled devices in `server/src/shm/services/library.py` (`data/shm/library.json`, `SHM_DATA`), sends them as `library` in the state message and runs the schedule every 15 s in the server's `TZ` (`services/scheduler.py`, `due_entries`, at most once per entry and minute). Presets are numbered slots 1–8 with an optional name; the schedule has up to 6 entries (time, days, action `>slot` or OFF, paused or not); disabled Zigbee lamps get no commands and are excluded from group commands and MASK. Entries for scenes or devices missing from the config are dropped at start.

The runtime resolves an explicit IANA `TZ` once before starting MQTT or the scheduler. An invalid name raises a configuration error at startup. An unset or empty `TZ` uses the server's local time.

CONF validates explicit MASK against the final disabled list before writing. A CONF-only PATCH requires the MQTT broker and Zigbee2MQTT bridge to be online and can save while group membership is incomplete. Mixed patches still require the scene's existing group to be ready. Once the write succeeds, each newly disabled lamp gets an addressed OFF. Scene commands and brightness corrections run only when the group is ready under the saved disabled list. Publish failures appear in the scene error until MQTT accepts the OFF or CONF re-enables the lamp. The server retries on reconnect and once a second while connected. Pending OFFs are kept in memory, and the final brightness correction excludes disabled lamps and their groups.

Library writes replace the on-disk file before applying changes in memory. A failed write returns HTTP 500 and leaves the current library and scene state available.

TIME POST and PUT use the `ScheduleEntryInput` OpenAPI model. New and edited times must be exactly five ASCII characters in 24-hour `HH:MM` format. Existing library entries retain their original times when loaded, including values accepted by the former time validator. The server assigns IDs on create and uses the path ID on update.

## Deploy

`compose.yaml` contains Mosquitto, Zigbee2MQTT, API and web services (see [Local development](local-dev.md#docker)). `deploy/zigbee2mqtt/configuration.yaml` sets `serial.adapter: ember` for the SONOFF ZBDongle-E in use and Zigbee channel 25, generates the network key and PAN IDs on first start, and assumes USB serial passthrough. Bulbs will need pairing to the new Zigbee network and assignment to the `main`, `dining` and `wc` groups ([Hardware](hardware.md)).

## README

`README.md` describes the prototype and deployment. WLED integration is **not yet implemented** in this repository; update code and README together when it is built.
