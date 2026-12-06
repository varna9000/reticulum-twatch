# Reticulum Watch — MicroPython Firmware for LilyGO T-Watch Ultra & T-Watch-S3

<p align="center">
  <img src="images/IMG_4569%20Large%20Medium.jpeg" width="200" alt="T-Watch Ultra preview 1" />
  <img src="images/IMG_4570%20Large%20Medium.jpeg" width="200" alt="T-Watch Ultra preview 2" />
  <img src="images/IMG_4571%20Large%20Medium.jpeg" width="200" alt="T-Watch Ultra preview 3" />
  <img src="images/IMG_4572%20Large%20Medium.jpeg" width="200" alt="T-Watch Ultra preview 4" />
</p>
<p align="center">
  <img src="images/IMG_4573%20Large%20Medium.jpeg" width="200" alt="T-Watch Ultra preview 5" />
  <img src="images/IMG_4574%20Large%20Medium.jpeg" width="200" alt="T-Watch Ultra preview 6" />
  <img src="images/IMG_4575%20Large%20Medium.jpeg" width="200" alt="T-Watch Ultra preview 7" />
  <img src="images/IMG_4576%20Large%20Medium.jpeg" width="200" alt="T-Watch Ultra preview 8" />
</p>

Hybrid **BLE RNode KISS Bridge + Standalone µReticulum Ping/Alert Watch** built on top of [`uP-reticulum`](https://github.com/varna9000/micropython-reticulum) for:

| Board | `--board` flag | Display | PSRAM / MicroPython Build | Sensors / Clock |
|---|---|---|---|---|
| **LilyGO T-Watch Ultra** | `twatch_ultra` *(default)* | 2.06" 410×502 CO5300 AMOLED | 8 MB **Quad** PSRAM (`TWATCH_ULTRA` BLE-PM, 32.768 kHz XTAL) | SX1262, AXP2101 (400 mA), PCF85063A, BHI260AP, DRV2605, MAX98357A, **MIA-M10Q GNSS** + BLE CTS (`0x1805`) / `CMD_TIME` |
| **LilyGO T-Watch-S3** | `twatch_s3` | 1.54" 240×240 ST7789V3 IPS | 8 MB **Octal (OPI)** PSRAM (`TWATCH_S3` BLE-PM) | SX1262, AXP2101 (**100 mA cap** for 470 mAh cell), PCF8563, BMA423, DRV2605L, MAX98357A + BLE CTS (`0x1805`) / `CMD_TIME` |

## How It Works

The watch acts as a **2-port Layer-2 hub** sharing the single SX1262 LoRa radio:

1. **Phone Companion (BLE RNode KISS):** Advertises Nordic UART Service (`6E400001-B5A3-F393-E0A9-E50E24DCCA9E`) as `RNode TWatch`. Phone apps (**ReticaMsgr**, Sideband, Columba, MeshChat) connect over BLE and use the watch's SX1262 LoRa radio transparently for full messaging and typing. Automatically syncs local wall-clock time via standard **BLE Current Time Service (`0x1805` / `0x2A2B`)** with persistent LE Secure bonding (plus RNode `CMD_TIME`).
2. **Watch Ping / Alert Identity (`uP-reticulum`):** Simultaneously runs a lightweight `uP-reticulum` leaf identity that answers `rnprobe` pings, receives direct LXMF alerts sent to the watch's hash (waking the screen with haptic + chime), and monitors LoRa signal telemetry (RSSI, SNR, noise floor, heard peers) even when your phone is disconnected.

## Power Management (v0.3.0)

- **Custom MicroPython BLE-PM Firmware:** Precompiled ESP32-S3 base images with **ESP-IDF FreeRTOS Tickless Idle + BLE Modem Sleep Mode 1 + CPU/MAC/BB power-down** (see [`tools/micropython_pm/`](tools/micropython_pm/README.md)). Keeps BLE connected 24/7 on battery at >99% hardware light-sleep duty cycle, negotiating low-power iOS-compliant BLE connection parameters (`60–100 ms`, slave latency `4`) while asleep and waking in `<1 ms` on PWR, BOOT, LoRa RX, BLE RX, or wrist-tilt.
- **Hardware Power & RTC Fixes:** Disables unused AXP2101 rails (`DCDC2–5`, `DLDO2`, `CPUSLDO`, `CHGLED`), enables `VBACKUP` RTC coin-cell charging (fixing `PCF85063A` clock resets), powers down AMOLED `VCI_EN` and puts `CST9217`/`FT6336U` touch into deep sleep/monitor mode when the screen is off, uses `BHI260AP` hardware `WRIST_TILT_GESTURE` at `1.8 V`, isolates unpowered peripheral pins, and calibrates the Ultra fuel gauge.
- **Snappier Touch:** IRQ-gated mid-swipe gesture detection on both `CST9217` (Ultra) and `FT6336U` (S3) for instant face switching.

## Watch Controls

- **Swipe Left / Right:** Switch between Watch Faces:
  1. **Clock Face (`STAT`):** Large RTC clock, date, battery % / USB charging indicator, BLE RNode badge, LoRa params, unread alert preview (tap bottom card for scannable `lxma://` QR code).
  2. **LoRa Signal Face (`RF`):** Live RSSI, SNR, measured noise floor, 32-packet RSSI sparkline, and recently heard peers.
  3. **Direct Alerts Face (`MSG`):** Recent direct pings/LXMF messages to the watch's RNS hash (tap any message for a full-screen scrollable reader, or tap the bottom address for the QR code).
  4. **Settings & Tools (`CFG` / `SYS`):** Switch themes (**Fallout Pip-Boy 3000**, **Oblivion HUD**, **Classic**), toggle BLE radio, haptics, chimes, wrist-raise wake, brightness, manual LoRa announce (and **GPS Sync** on Ultra).
- **Swipe Up / Down on Clock Face:** Quick-cycle watch face theme.
- **PWR short press:** Wake / sleep display (automatically enters tickless light sleep + BLE modem sleep on battery; stays awake at 80 MHz on USB for REPL access).
- **BOOT short / long press (Ultra only):** Wake/sleep or manually broadcast a LoRa announce.

## Configuring LoRa Parameters

The firmware ships with EU868 defaults (`868.8 MHz`, SF8, BW 125 kHz, CR 5, 14 dBm). You can change them in two ways:

1. **Over BLE from your phone app (Recommended — no USB needed):**
   - Connect **ReticaMsgr**, Sideband, Columba, or MeshChat to **`RNode TWatch`** over BLE with your desired frequency, bandwidth, spreading factor, coding rate, and TX power.
   - As soon as the app configures the RNode radio, the watch applies the settings live to the SX1262 and **persists them to `/rns/watch_prefs.json`**.
   - On every subsequent reboot (including standalone use without a phone), the watch automatically loads those saved LoRa parameters.
2. **Directly in `config.py` over USB:**
   - `config.py` lives on the writable LittleFS2 filesystem, so you can edit `LORA_PARAMS` (along with `WATCH_NAME`, `BLE_NAME`, `TZ_OFFSET_HOURS`, and screen sleep timeouts) in [`firmware/config.py`](firmware/config.py) and upload it via `tools/deploy.py put` or `mpremote`.

## Quick Flash (Prebuilt Releases)

Download the matching 4 MiB image from [**Releases**](https://github.com/varna9000/reticulum-twatch/releases) (includes custom MicroPython v1.29.0 BLE-PM + `uP-reticulum` + watch firmware):

```bash
# LilyGO T-Watch Ultra (Quad PSRAM + 32.768 kHz XTAL):
esptool --chip esp32s3 --port /dev/cu.usbmodem1101 --baud 460800 write-flash 0x0 twatch_ultra_firmware.bin

# LilyGO T-Watch-S3 SX1262 (Octal PSRAM):
esptool --chip esp32s3 --port /dev/cu.usbmodem1101 --baud 460800 write-flash 0x0 twatch_s3_firmware.bin
```

## Deploying from Source

Clone with submodules (`vendor/uP-reticulum` tracks [`micropython-reticulum`](https://github.com/varna9000/micropython-reticulum)):

```bash
git clone --recurse-submodules git@github.com:varna9000/reticulum-twatch.git
cd reticulum-twatch
chmod +x tools/deploy_all.sh

# LilyGO T-Watch Ultra (default):
./tools/deploy_all.sh --with-deps              # first time
./tools/deploy_all.sh                          # firmware-only update

# LilyGO T-Watch-S3:
./tools/deploy_all.sh --board twatch_s3 --with-deps   # first time
./tools/deploy_all.sh --board twatch_s3               # firmware-only update
```

To rebuild the custom MicroPython BLE-PM base binaries from source with ESP-IDF v5.4, see [`tools/micropython_pm/README.md`](tools/micropython_pm/README.md).
