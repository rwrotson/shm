# Pi agent (`pi/`)

uv package `shm-pi` (module `shm_pi`, Python 3.11+, `rpi-ws281x` is Linux-only; no dependency on the server package). Check with `cd pi && uv run poe check`.

- `shm_pi.agent` (`python -m shm_pi.agent --scene line [--dry-run]`) drives one WS2812 strip over the Raspberry Pi's PWM/DMA via `rpi_ws281x` and talks MQTT: it reads `<topic>/set` and publishes `<topic>/state`. `shm_pi.scene` reads only what the agent needs from the scene in `config/setup.toml` (topics, LED count, current limit; `--config` or `SHM_CONFIG` pick another file), `shm_pi.strip` renders frames, `shm_pi.env` reads `MQTT_*`. `server/tests/devices/test_pi_parity.py` keeps its render identical to `server/src/app/devices/strip.py`.
- The prototype uses the Pi for **one** 432-LED balcony strip (the Line scene). The user has since moved toward WT32-ETH01 + WLED for strip control; treat Pi support as an existing prototype/possible fallback, not proof that the ESP32 integration is done ([Hardware](hardware.md)). Do not run the Pi agent and a future WLED controller on the same strip.
- The agent accepts floats in strip commands; it rejects old retained MQTT commands containing `speed` (now `velocity`) and waits for a new command. Deploy the API, panel and Pi agent together.
- Deployment: `deploy/shm-pi.service` (`/opt/shm/pi`, `/etc/shm-pi.env` with `MQTT_HOST` and `MQTT_PORT`, `python -m shm_pi.agent --scene line`); setup steps are in the Pi section of `README.md`.
