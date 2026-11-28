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

Hybrid **BLE RNode KISS Bridge + Standalone µReticulum Ping/Alert Watch** built on top of [`uP-reticulum`](../uP-reticulum) for:

| Board | `--board` flag | Display | PSRAM / MicroPython Build | Sensors / Clock |
|---|---|---|---|---|
| **LilyGO T-Watch Ultra** | `twatch_ultra` *(default)* | 2.06" 410×502 CO5300 AMOLED | 8 MB **Quad** PSRAM (`ESP32_GENERIC_S3`) | SX1262, AXP2101 (400 mA), PCF85063A, BHI260AP, DRV2605, MAX98357A, **MIA-M10Q GNSS** + BLE `CMD_TIME` clock sync |
| **LilyGO T-Watch-S3** | `twatch_s3` | 1.54" 240×240 ST7789V3 IPS | 8 MB **Octal (OPI)** PSRAM (`ESP32_GENERIC_S3-SPIRAM_OCT`) | SX1262, AXP2101 (**100 mA cap** for 470 mAh cell), PCF8563, BMA423, DRV2605L, MAX98357A (BLE `CMD_TIME` clock sync; no GNSS/SD/NFC) |

## How It Works

The watch acts as a **2-port Layer-2 hub** sharing the single SX1262 LoRa radio:

1. **Phone Companion (BLE RNode KISS):** Advertises Nordic UART Service (`6E400001-B5A3-F393-E0A9-E50E24DCCA9E`) as `RNode TWatch`. Phone apps (**ReticaMsgr**, Sideband, Columba, MeshChat) connect over BLE and use the watch's SX1262 LoRa radio transparently for full messaging and typing.
2. **Watch Ping / Alert Identity (`uP-reticulum`):** Simultaneously runs a lightweight `uP-reticulum` leaf identity that answers `rnprobe` pings, receives direct LXMF alerts sent to the watch's hash (waking the screen with haptic + chime), and monitors LoRa signal telemetry (RSSI, SNR, noise floor, heard peers) even when your phone is disconnected.

## Watch Controls

- **Swipe Left / Right:** Switch between Watch Faces:
  1. **Clock Face (`STAT`):** Large RTC clock, date, battery % / USB charging indicator, BLE RNode badge, LoRa params, unread alert preview (tap bottom card for scannable `lxma://` QR code).
  2. **LoRa Signal Face (`RF`):** Live RSSI, SNR, measured noise floor, 32-packet RSSI sparkline, and recently heard peers.
  3. **Direct Alerts Face (`MSG`):** Recent direct pings/LXMF messages to the watch's RNS hash + full watch address (tap for QR code).
  4. **Settings Face (`CFG`):** Switch themes (**Fallout Pip-Boy 3000**, **Oblivion HUD**, **Classic**), toggle haptics, chimes, wrist-raise wake, brightness, manual LoRa announce (and **GPS Sync** on Ultra).
- **Swipe Up / Down on Clock Face:** Quick-cycle watch face theme.
- **PWR short press:** Wake / sleep display (drops CPU to 80 MHz while screen is off).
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

Download the matching 4 MiB image from [**Releases**](https://github.com/varna9000/reticulum-twatch/releases) (includes MicroPython v1.29.0 + `uP-reticulum` + watch firmware):

```bash
# LilyGO T-Watch Ultra (Quad PSRAM):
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

# LilyGO T-Watch-S3 (flash MicroPython ESP32_GENERIC_S3-SPIRAM_OCT first!):
./tools/deploy_all.sh --board twatch_s3 --with-deps   # first time
./tools/deploy_all.sh --board twatch_s3               # firmware-only update
```
