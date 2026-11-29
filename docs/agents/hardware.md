# Hardware and progress

This file records the user's hardware, decisions and current progress. Keep it current when the hardware state changes. Do not put credentials, VPN private keys, preshared keys, Wi-Fi passwords, Zigbee network keys or device local keys here.

## Goal context

- Avoid Tuya cloud, TinyTuya, proprietary application dependencies and vendor-only local APIs.
- Keep room for future control of individual bulbs and strips; the first UI controls zones. Future inputs such as MIDI controllers and a Telegram bot should go through the same application API.

## Hardware and zones

- Linux home server and Raspberry Pi 3 Model B+.
- Balcony: three 5 V addressable WS2812/WS2812B strips, with 432, 300, and 300 LEDs. The 432-LED strip is the Line scene; the two 300-LED strips form the Garland scene. The 432-LED strip is 3 m. The user described each other strip as "30" without a clear unit; confirm its actual physical length before planning power injection or wiring.
- Power supply: the existing 5 V 10 A (50 W) is too small. The user chose (2026-10-13) a generic DLED 5 V 60 A, 300 W supply with a fan and a barrier terminal block (L, N, ⏚, 3×V+, 3×V−), not a Mean Well. It is not tested under load and probably cannot hold 60 A for long; keep the total near 40 A and check its heat. It feeds a 12-way ATC/ATO fuse block (one + stud, one − stud, M5 or M6 to be checked; 12 output screws and a 12-screw minus bus, M4) through 3 × 2.5 mm² wires per pole. Line is fed at both ends: start ПВС 2×2.5 (3 m, 15 A fuse), end ПВС 2×4 (6 m, 15 A fuse); Garland outputs use 10 A fuses, the controller 1 A. The wiring sheet with the fuse-block and breadboard layouts is the user's private artifact «Схема балконных лент».
- The user will use saturated colours, not white: by the code's model two-channel colours (magenta, cyan, yellow) at 100 % draw about 42 A for all 1032 LEDs, pink about 32 A, blue about 22 A, full white about 63 A. `config/setup.toml` sets rating 60 A, meter 72 A and limits Line 20 A + Garland 20 A = 40 A (2026-10-13, for the generic supply), which slightly dims full-brightness two-channel colours on Garland. Design power distribution, wire gauge, fuses, injection points, common ground and current limits before attaching strips. The code's current limit is only an estimate.
- Living room (Main): five Zigbee bulbs, Tuya TS0505B (`_TZ3210_cxxhdfmg`, RGB+CCT; Zigbee2MQTT exposes `state`, `brightness`, `color_temp`, `color_xy` only and converts the API's hue/saturation to xy). Paired 2026-11-29 and named `main_1`…`main_5` by physical position, which is also the MASK order. Kitchen (Dining): three. Bathroom (WC): three. Dining and WC bulbs are also Tuya TS0505B, paired 2026-11-29 and named `dining_1`…`dining_3` and `wc_1`…`wc_3` by physical position. Exact bulb models and supported color features are still unknown.
- Existing Zigbee gateway: Smart Zigbee LAN Gateway ZY-GO2, previously managed by the SmartHome app. It was found at `192.168.1.10`; prior probing found Tuya protocol 3.4 on TCP 6668, without a verified Zigbee coordinator interface for Zigbee2MQTT. The coordinator in use is a SONOFF ZBDongle-E ("Zigbee 3.0 USB Dongle Plus V2", EFR32MG21, CP210x, EmberZNet 7.4.4, `serial.adapter: ember`) on the home server's USB, not the Dongle-M planned earlier. Do not assume the existing gateway can be used directly with Zigbee2MQTT. `scripts/probe_gateway.py` only reads open TCP ports and HTTP pages of that gateway.
- Ethernet ESP32: WT32-ETH01 / ESP32-ETH01 V1.4 V1781, intended to run WLED and drive the balcony strips. USB–UART adapter: V287, sold as a CH340G adapter with CTS/RTS. The user is new to flashing and wiring ESP32 boards; explain physical steps explicitly.

## Current hardware progress (2026-10-03)

- The user reported that WLED installed successfully on the WT32-ETH01 after being instructed to select the **ESP32 Ethernet** build. The exact selected build has not been independently confirmed. The user has not yet confirmed normal boot, WLED web access, Ethernet configuration, or LED output.
- On the USB–UART adapter, one jumper must bridge the middle `S1` pin to `3V3`. With both jumpers removed, neither Mac detected it over USB even though its power LED lit and TXD had voltage. After setting `S1–3V3`, macOS showed `USB Serial` in `ioreg -p IOUSB -w0` and `/dev/cu.usbserial-1120`. With the adapter alone connected, the user measured `TXD–GND = 3.3 V`. The purpose of the second jumper has not been identified; leave it out until identified from board markings or a photo. The serial port name may change after reconnecting.
- Flash wiring used: adapter `5V → ESP 5V`, `GND → GND`, `TXD → ESP RX0`, `RXD → ESP TX0`. `IO0 → GND` was held for bootloader entry; a momentary `EN → GND` reset started flashing. Disconnect USB before changing wiring. Never bridge the adapter's `5V` and `3V3` pins. Do not feed both 5 V and 3.3 V power inputs on the WT32-ETH01.
- Immediate next step: remove the temporary `IO0–GND` jumper, reboot the ESP32, connect to `WLED-AP` (default password `wled1234`) and open `http://4.3.2.1`. In WLED, use **Config → WiFi Setup → Ethernet type: WT32-ETH01**, save, connect Ethernet, then find the DHCP address in the router. The strips are still disconnected. If the AP does not appear, troubleshoot boot over the working serial port.
- Before connecting any strips, verify suitable output GPIOs that do not conflict with Ethernet or boot strapping, determine the three-output wiring and logic-level shifting, and resolve the 5 V power budget. WLED's Pin Info screen can help check reserved GPIOs.
- WLED integration in this repository is not implemented yet; the Pi agent is the existing prototype path for the 432-LED strip ([Pi agent](pi.md)).

## Server deployment (2026-11-29)

- The stack runs with Docker Compose in `~/shm` on the home server (`ssh uyehome`, Ubuntu, LAN `192.168.1.15`): panel `http://192.168.1.15:8088`, Zigbee2MQTT UI `:8080`, MQTT `:1883`. The code is copied from the Mac with `rsync` (no Git checkout on the server); the server-only `.env` sets the dongle's `/dev/serial/by-id/usb-Itead_Sonoff_Zigbee_3.0_USB_Dongle_Plus_V2_…` path, `LAN_BIND_IP=192.168.1.15`, `SHM_DEMO=0`, `TZ=Europe/Moscow`.
- Docker networks on that server have no working outbound DNS (ufw blocks the router's resolver), so `compose.yaml` builds images with `network: host`; running containers need no outside DNS. Leave the server's Docker daemon config alone: it also runs other infrastructure.
- Zigbee network: channel 25 since 2026-11-29 (was 11, under the strong Wi-Fi channel 1; changed by Zigbee2MQTT on restart, all 11 bulbs followed; the old config is `data/zigbee2mqtt/configuration.yaml.bak-ch11` on the server), network key and PAN IDs generated on first start (only in `data/zigbee2mqtt/`). The coordinator originates at most 9 broadcasts per ~10.6 s, which limits group commands ([Backend](server.md#sending-to-devices)). Verified on Main: group on/off, colour, brightness, MASK, parameter change while off, preset save and load, schedule in Moscow time. All 11 bulbs are paired and in their groups (`main` 5, `dining` 3, `wc` 3).

## References

- WLED first boot: <https://kno.wled.ge/basics/getting-started/>
- WLED Ethernet setup: <https://kno.wled.ge/features/ethernet-lan/>
- WT32-ETH01 pins and power: <https://wiki.wireless-tag.com/docs/en/WT32-ETH01/board_features.html>
- Zigbee2MQTT adapters: <https://www.zigbee2mqtt.io/guide/adapters/>
