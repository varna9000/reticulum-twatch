#!/usr/bin/env bash
set -euo pipefail

PY="${PY:-python3}"
export WATCH_PORT="${WATCH_PORT:-/dev/cu.usbmodem1101}"
UP_RETICULUM="${UP_RETICULUM:-vendor/uP-reticulum}"
LORA_LIB="${LORA_LIB:-../reticulum-tdeck/lib/lora}"

BOARD="twatch_ultra"
WITH_DEPS=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --board)
      BOARD="${2:?Missing board name after --board}"
      shift 2
      ;;
    --board=*)
      BOARD="${1#*=}"
      shift
      ;;
    --with-deps)
      WITH_DEPS=1
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--board twatch_ultra|twatch_s3] [--with-deps]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      echo "Usage: $0 [--board twatch_ultra|twatch_s3] [--with-deps]" >&2
      exit 1
      ;;
  esac
done

if [[ "$BOARD" != "twatch_ultra" && "$BOARD" != "twatch_s3" ]]; then
  echo "Unsupported board: $BOARD (expected twatch_ultra or twatch_s3)" >&2
  exit 1
fi

echo "==> Syncing watch firmware for ${BOARD} to ${WATCH_PORT}..."

# Write board_id.py marker (same pattern as reticulum-tdeck)
TMP_BOARD_ID="$(mktemp)"
trap 'rm -f "$TMP_BOARD_ID"' EXIT
printf 'BOARD = "%s"\n' "$BOARD" > "$TMP_BOARD_ID"
"$PY" tools/deploy.py put "$TMP_BOARD_ID" board_id.py

# Shared hw drivers
for f in __init__.py axp2101.py board.py drv2605.py pcf85063a.py speaker.py; do
  "$PY" tools/deploy.py put "firmware/hw/$f" "hw/$f"
done

# Board-specific hw drivers & UI
if [[ "$BOARD" == "twatch_ultra" ]]; then
  for f in board_twatch_ultra.py xl9555.py co5300.py cst9217.py bhi260.py gnss.py; do
    "$PY" tools/deploy.py put "firmware/hw/$f" "hw/$f"
  done
  for f in __init__.py colors.py gfx.py qr.py faces.py; do
    "$PY" tools/deploy.py put "firmware/ui/$f" "ui/$f"
  done
  if [[ -f tools/firmware/bhi260.fw ]]; then
    "$PY" tools/deploy.py put tools/firmware/bhi260.fw bhi260.fw
  fi
else
  for f in board_twatch_s3.py st7789.py ft6336u.py bma423.py; do
    "$PY" tools/deploy.py put "firmware/hw/$f" "hw/$f"
  done
  for f in __init__.py colors.py gfx.py qr.py faces_240.py; do
    "$PY" tools/deploy.py put "firmware/ui/$f" "ui/$f"
  done
fi

"$PY" tools/deploy.py sync firmware/app app
"$PY" tools/deploy.py sync firmware/radio radio
"$PY" tools/deploy.py put firmware/config.py config.py
"$PY" tools/deploy.py put firmware/main.py main.py

if [[ "$WITH_DEPS" == "1" ]]; then
  echo "==> Syncing uP-reticulum and lora-sx126x dependencies..."
  if [[ -d "$LORA_LIB" ]]; then
    "$PY" tools/deploy.py sync "$LORA_LIB" lib/lora
  else
    echo "WARNING: LORA_LIB not found at $LORA_LIB (install micropython-lora sx126x into :lib/lora)" >&2
  fi
  "$PY" tools/deploy.py put "${UP_RETICULUM}/firmware/lib/ed25519_iram.mpy" lib/ed25519_iram.mpy
  "$PY" tools/deploy.py sync "${UP_RETICULUM}/firmware/urns" urns
fi

echo "==> Done (${BOARD})!"
