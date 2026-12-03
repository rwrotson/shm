# Frontend (`client/`)

The panel uses TypeScript, CSS, Vite and pnpm. Low latency is the priority. Use the existing application API for future MIDI or Telegram inputs. Keep room for individual bulb and strip control alongside scene control.

- See the [client README](../../client/README.md) for a quick start and [Local development](local-dev.md) for commands, ports and checks.
- Follow [Styles](styles.md) for layout, typography, keyboard behavior and visual verification. Update that guide when those rules change.

## Layers

Imports go down through `main → input → features → net → state → ui → core`. ESLint checks layer boundaries and cycles.

- `core/` holds data shapes and calculations without DOM access. The strip current estimate in `current.ts` follows the Python implementation in [strip.py](../../server/src/shm/devices/strip.py). MASK and LOG share lamp-number helpers in `lamps.ts`.
- `ui/` holds reusable UI primitives. Use the existing `markup` template for escaped attributes and `text()` or `pixelText` for text content derived from data. Share the `ResizeObserver` in `resize.ts` for whole-pixel layout.
- Use `showMarkup` for tab screen replacements. It unregisters resize observations on the old children before replacing them and restores focus by control key when possible.
- `state/` holds server and card state. Use `changeScene` for local edits sent to the server and `touchScene` for UI-only changes. Events are synchronous and listeners run in registration order.
- `features/scenes/` owns the grid, cards, CTRL faders, MASK and tab screens. Startup and input handlers use its `index.ts` entry point. PSU, LOG, connection status and KEYS live in `features/`.
- `input/` dispatches pointer and keyboard events. Keep KEYS derived from the binding table in `features/keys.ts` and use the same shortcut descriptors for key matching and underlines.
- `main.ts` starts panel modules and imports CSS in cascade order. Put reusable components and their CSS together in `ui/`. Use the tokens in `styles/tokens.css`. Keep font and mark assets as separate hashed files and preserve computed styles when changing the build.

## Scene controls

- Keep slider positions in MIDI units (0–127). Hue maps to degrees by `position * 360 / 128` and reaches 357.1875° at position 127. Saturation, brightness and Velocity map to percentages by `position * 100 / 127`. Dragging stays continuous and the displayed number is rounded. Keep the range input synchronized with the rendered position even while it has focus, so keyboard adjustment moves one MIDI position from that value. The store protects held and recently edited fields when computing what the panel renders.
- A parameter or effect edit on an off scene keeps it off. Omit `power` from those PATCH requests. Power actions, presets and the schedule may change it. Preserve the physical defaults.
- LAMP mode (`CardState.lampMode`, UI-only) makes HUE, SATURATION and BRIGHTNESS edit the lamp under the MASK cursor (`editedLamp` in `features/scenes/mask.ts`). The panel always sends the whole `lamps` map (`withLampField`, `withoutLamp` in `core/lamps.ts`), so the PATCH queue merge and reconciliation treat `lamps` as one field. `lampValues` mirrors the server's `effective`.
- On a Zigbee scene, saturation zero uses white LEDs and hue controls the colour temperature. Match the cool-to-warm HUE scale (warmest at the right end) and the colour shown in the square, hex readout and preset swatches. Use the existing `sceneHex` and `kelvinToRgb` calculations.
- The panel derives its `Effect` type from the generated scene state. Use `effectOptions` to set the fader order. Send an effect change when the fader enters a different zone. The gap-tick calculation must keep ticks distinct and ordered.
- Keep preset and schedule behavior aligned with [Backend](server.md#library-and-schedule). SAVE and DELETE ask for confirmation on overwrite and deletion. LOAD marks the applied slot until the next change. CONF excludes disabled lamps from MASK and group commands. Strip device rows are read-only and device additions go through `config/setup.toml`. CONF lists the strips of a strip scene with their LED counts from the generated `StripSceneConfig` type.
- Keep PSU and LOG in the main panel. The former `/mixer/` route was removed at the user's request.

## API and synchronization

- Use scene names in client code (`SceneId`, `SceneState`, `.scene-card`, `data-scene`). The API keeps its `zones` field and `/api/zones/` paths. A fader zone is a segment of a control.
- Preserve the PATCH queue behavior in `net/patch-queue.ts`. The first edit goes out immediately. Adjacent ordinary edits merge. PATCH requests go out at most once every 40 ms with one request in flight per scene. [Backend](server.md#sending-to-devices) covers device pacing.
- Each CONF edit sends its own disabled-only PATCH in the same scene queue and splits the surrounding batches. An incomplete Zigbee group can accept CONF even when earlier ordinary edits fail.
- SAVE, LOAD and preset DEL share the scene's queue with PATCH. They wait for earlier commands to finish and start a new batch for later edits. Other scenes keep sending independently.
- A successful SAVE clears the preset name field and its draft if the user has not edited the name since submitting it. Failed saves and tab switches preserve the draft.
- `net/sync.ts` orders full HTTP and WebSocket snapshots by server instance and sequence. A connected socket that has delivered a snapshot owns instance changes. Config failures retry independently of the socket. Startup and instance changes buffer the latest snapshot until its config arrives. Config replies carry the server instance, and requests from superseded instances are ignored. Matching config keeps the current cards and their UI state. Changed config rebuilds the scene grid and PSU from the new setup.
- After a WebSocket closes, the header shows RECONNECTING while accepted HTTP snapshots continue to update panel state. The first accepted frame from the replacement socket restores the broker status.
- PATCH and library mutations capture the instance of the rendered setup and state and send it as `X-SHM-Instance-ID`. A known restart discards queued edits and their local overlays, cancels queued SAVE, LOAD and preset DEL, and blocks writes until a matching setup and snapshot render. A mutation conflict also retires the rendered instance and lets a control GET resync even if its old WebSocket is still open. The panel never replays the rejected mutation.
- `net/socket.ts` ignores `ping` frames for state; only `state` frames count as socket snapshots or end RECONNECTING. A socket with no frame of either kind for 40 s (`SILENCE_LIMIT_MS`, over twice the server ping interval) is abandoned: its handlers are detached and it is closed, and the panel goes through the normal RECONNECTING path without waiting for `close`, which a half-open socket may never fire. When the page resumes (`visibilitychange` to visible, `pageshow` for iOS back-forward cache restores, window `focus` or `online`, deduplicated within 1 s) it reconnects at once if the socket has been quiet for 20 s (`RESUME_QUIET_MS`), otherwise checks the silence limit, and resyncs over HTTP with `load()`. While visible with an open socket it also calls `load()` every 30 s (`POLL_MS`), so a phone converges even if a frame was lost. Hiding the page releases held faders (`input/pointer.ts`), because a finger lifted while hidden sends no `pointerup`.
- The panel keeps the last server snapshot and overlays versioned local edits. A successful PATCH confirms its fields by scene revision in the same instance. Each field reconciles after the one-second protection following an edit or fader release, using the last saved snapshot and making a control GET if the series has no confirming snapshot. Errors remove only the edits in the failed request. CONF derives visible MASK from the final disabled list.
- HTTP requests have a three-second deadline covering headers and body. Timeout, network and HTTP errors have distinct messages, and HTTP errors show server validation details. After a failed PATCH the queue releases the scene and reconciles in the background without retrying the command. Library requests also reload state after a failure.
- The panel supports only the current API contract: snapshots always carry `library` and `sync`, and strip scenes always carry `leds`, `strips` and `current_limit_ma`. Do not add fallbacks for older servers.
- Run `pnpm api:gen` after server contract changes. The generator uses the fixture setup and an in-memory library. Commit the generated types. `pnpm api:check` compares them against a fresh generation as part of `pnpm check`.
- TIME create and edit use the generated `ScheduleEntryInput` request type. The schedule in state uses `ScheduleEntry` and supplies the ID used in edit and delete URLs.
- TIME allows one write per draft until the request and state reload finish. A successful write closes only the draft that submitted it. A failure keeps that draft open for retry if it is still current.
- TIME generates a fresh `Idempotency-Key` on the first SAVE of a new draft, using `crypto.getRandomValues` so it works over HTTP on the LAN. If the create outcome is uncertain, SAVE resends the original payload and key, including after a same-setup API restart. If the user edited the draft in the meantime, TIME sends the updated fields by PUT to the recovered entry ID. A failed PUT leaves the draft in edit mode with that ID. A definite validation rejection lets the next SAVE send corrected fields with a fresh key.

## Tests

- Run `pnpm check` from `client/` for formatting, types, lint and Vitest. Use `pnpm check:full` for the Playwright suite as well. Vitest tests live in `tests/unit/`; build scene states and snapshots with the factories in `tests/support/state.ts`. Use the Python fixture and `tests/support/python.ts` for cross-checks against server behavior.
- Playwright specs in `tests/e2e/` cover pixel geometry, real keyboard input, power, scene tabs and setup. Share the panel fixtures in `tests/support/`. Its fake API echoes PATCH requests and uses state computed from the server fixture.
- The live Playwright sync tests use isolated FastAPI demos with the shared test setup. They check remote changes across two tabs, resynchronization after a disconnect, config retry on the original socket, API restarts with the same or changed scene setup and stale PATCH and SAVE requests reaching a restarted API before the panel sees it.
- CI runs the live sync and scene screen specs in Chrome. See [Local development](local-dev.md#github-actions) for the matching local command.
- Run the snapshot test for refactors that preserve the UI. It checks DOM, computed styles and pixels of 128 states on Chrome 157. Keep the warm-up capture that stabilizes KEYS font metrics. See [Local development](local-dev.md#checks) for Chrome and snapshot commands.
