# Custom MicroPython ESP32-S3 BLE-PM Builds (`TWATCH_ULTRA` & `TWATCH_S3`)

These precompiled base firmwares enable industry-standard smartwatch power management on ESP32-S3 with BLE staying connected 24/7:

- **ESP-IDF FreeRTOS Tickless Idle** (`CONFIG_FREERTOS_USE_TICKLESS_IDLE=y`, `CONFIG_FREERTOS_HZ=1000`, `CONFIG_FREERTOS_IDLE_TIME_BEFORE_SLEEP=3`, `CONFIG_FREERTOS_UNICORE=y`)
- **ESP32-S3 BLE Modem Sleep Mode 1 + MAC/BB Power-Down** (`CONFIG_BT_CTRL_MODEM_SLEEP=y`, `CONFIG_BT_CTRL_MODEM_SLEEP_MODE_1=y`, `CONFIG_ESP_PHY_MAC_BB_PD=y`)
- **CPU Power-Down in Light Sleep** (`CONFIG_PM_POWER_DOWN_CPU_IN_LIGHT_SLEEP=y`)
- **Board-matched low-power clock:**
  - `TWATCH_ULTRA`: Quad PSRAM 8 MB + external 32.768 kHz crystal `Y2` (`CONFIG_RTC_CLK_SRC_EXT_CRYS=y`, `CONFIG_BT_CTRL_LPCLK_SEL_EXT_32K_XTAL=y`, `CONFIG_BT_CTRL_MAIN_XTAL_PU_DURING_LIGHT_SLEEP=n`)
  - `TWATCH_S3`: Octal PSRAM 8 MB + main XTAL LPCLK (`CONFIG_BT_CTRL_LPCLK_SEL_MAIN_XTAL=y`, `CONFIG_BT_CTRL_MAIN_XTAL_PU_DURING_LIGHT_SLEEP=y`, keeping GPIO16 free for Touch IRQ)
- **MicroPython Runtime Hooks (`tickless_ble_pm.patch`):**
  - Implements `MICROPY_INTERNAL_WFE(TIMEOUT_MS)` & `MICROPY_SCHED_HOOK_SCHEDULED` so `uasyncio` / `select.poll` blocks for full sleep intervals instead of waking every 1 tick.
  - Wakes `mp_main_task_handle` immediately after NimBLE IRQ callbacks on `ble_host_task`.
  - Exposes `esp32.set_pm(max_mhz, min_mhz, light_sleep)`, `esp32.pm_wake_pins(pins)`, `esp32.pm_stats(reset=False)`, and `esp32.ble_update_conn_params(conn_handle, min_ms, max_ms, latency, timeout_ms)`.
  - Uses IRAM light-sleep enter/exit callbacks to arm GPIO level wakeups (`PMU_IRQ`, `BOOT`, `LORA_DIO1`, `BHI260_INT`) strictly during hardware light sleep and restore edge interrupts on wake without level-interrupt storms.

## Rebuilding From Source (ESP-IDF v5.4.3 + MicroPython v1.29)

```bash
git clone https://github.com/micropython/micropython.git
cd micropython
git apply /path/to/reticulum-watch/tools/micropython_pm/tickless_ble_pm.patch
cp -r /path/to/reticulum-watch/tools/micropython_pm/boards/* ports/esp32/boards/

source ~/esp/esp-idf-v5.4/export.sh
make -C mpy-cross -j
make -C ports/esp32 BOARD=TWATCH_ULTRA submodules
make -C ports/esp32 BOARD=TWATCH_ULTRA -j
make -C ports/esp32 BOARD=TWATCH_S3 -j

cp ports/esp32/build-TWATCH_ULTRA/firmware.bin /path/to/reticulum-watch/tools/firmware/TWATCH_ULTRA-v1.29.0-ble-pm.bin
cp ports/esp32/build-TWATCH_S3/firmware.bin /path/to/reticulum-watch/tools/firmware/TWATCH_S3-v1.29.0-ble-pm.bin
```
