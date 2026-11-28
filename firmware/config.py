"""Configuration for Reticulum T-Watch Ultra firmware."""

# Display name for this watch's lightweight ping/alert RNS identity
WATCH_NAME = "T-Watch"

# BLE advertised device name (must start with "RNode " for RNodeInterface discovery)
BLE_NAME = "RNode TWatch"

# Default LoRa parameters (overridden live whenever phone configures RNode over BLE)
LORA_PARAMS = {
    "name": "LoRa SX1262",
    "freq_khz": 868800,
    "sf": 8,
    "bw": "125",
    "coding_rate": 5,
    "tx_power": 14,
    "preamble_len": 8,
    "crc_en": True,
    "syncword": 0x1424,
    "lbt_rssi": "auto",
    "lbt_max_ms": 2000,
}

# Mirror packets between BLE RNode port and local watch uP-reticulum (0-hop neighbor)
LOOPBACK_BLE_LOCAL = True

# Screen power management
BRIGHTNESS_ACTIVE = 190
BRIGHTNESS_DIM = 40
SCREEN_DIM_MS = 6_000
SCREEN_SLEEP_MS = 10_000

# Watch periodic announce interval (seconds); set 0 to disable auto-announce
ANNOUNCE_INTERVAL_S = 1800

# One-shot GPS (u-blox MIA-M10Q) clock sync on boot, then power off BLDO1
GNSS_SYNC_ON_BOOT = True
GNSS_SYNC_TIMEOUT_S = 90
TZ_OFFSET_HOURS = 2  # Local timezone offset from UTC (e.g. +2 for EET)
