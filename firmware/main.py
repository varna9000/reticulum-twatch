"""Main entry point for Reticulum Watch (LilyGO T-Watch Ultra & T-Watch-S3)."""

import gc
import sys
import time
import machine

# Check board marker early so Ultra keeps line-1 BOOT safe mode (T-Watch-S3 has no BOOT button)
try:
    from board_id import BOARD as _BOOT_BOARD
except ImportError:
    _BOOT_BOARD = "twatch_ultra"

if _BOOT_BOARD != "twatch_s3":
    # Hold BOOT (GPIO0) right after RST to drop straight into REPL safe mode (before heavy imports)
    if machine.Pin(0, machine.Pin.IN, machine.Pin.PULL_UP).value() == 0:
        print("SAFE MODE (BOOT held) - REPL ready")
        sys.exit()

import uasyncio as asyncio

import config
from hw.board import (
    WatchBoard,
    GESTURE_LEFT,
    GESTURE_RIGHT,
    GESTURE_UP,
    GESTURE_DOWN,
    GESTURE_TAP,
)
if WatchBoard.HAS_GNSS:
    from hw.gnss import sync_clock_once
else:
    sync_clock_once = None

from app.state import WatchState
if WatchBoard.SCREEN_W <= 240:
    from ui.faces_240 import WatchUI
else:
    from ui.faces import WatchUI
from radio.rnode_ble import RNodeBLEBridge

# Pre-import uP-reticulum in recommended order (before crypto key derivation)
gc.threshold(4096)
from urns import Reticulum, Identity, Destination, Transport
from urns.lxmf import LXMRouter
from radio.hybrid_lora import HybridLoRaInterface


def _hex(b):
    return "".join("%02x" % x for x in b)


class WatchApp:
    def __init__(self):
        self.board = WatchBoard()
        self.state = WatchState()
        self.state.watch_name = config.WATCH_NAME
        self.state.ble_name = config.BLE_NAME
        self.ui = None
        self.rns = None
        self.lora = None
        self.ble = None
        self.lxmf = None
        self.dest = None

        self._screen_asleep = False
        self._screen_dimmed = False
        self._last_activity_ms = time.ticks_ms()
        self._ble_time_synced = False
        self._wake_flag = asyncio.ThreadSafeFlag() if hasattr(asyncio, "ThreadSafeFlag") else None
        self._has_auto_pm = False
        try:
            import esp32
            self._has_auto_pm = hasattr(esp32, "set_pm") and hasattr(esp32, "pm_wake_pins")
        except Exception:
            pass

    def _apply_pm(self, asleep):
        """Apply ESP-IDF DFS + automatic tickless light sleep when supported, else machine.freq()."""
        if self._has_auto_pm:
            try:
                import esp32
                if asleep and not self.state.usb_power and not self.state.gnss_active:
                    dio1 = getattr(self.lora, "_dio1_irq_pin", None) if self.lora is not None else None
                    wake_pins = (
                        self.board.get_pm_wake_pins(lora_dio1_pin=dio1, wrist_wake=self.state.wrist_wake_on)
                        if hasattr(self.board, "get_pm_wake_pins")
                        else []
                    )
                    esp32.pm_wake_pins(wake_pins)
                    # Automatic tickless light sleep + BLE modem sleep (80 MHz bursts, 40 MHz idle, light sleep ON)
                    esp32.set_pm(80, 40, True)
                elif asleep:
                    # USB plugged in or GNSS UART active: keep >= 80 MHz and light sleep OFF so USB REPL stays alive
                    esp32.pm_wake_pins(None)
                    esp32.set_pm(80, 80, False)
                else:
                    # Screen awake: fast 160 MHz UI bursts, DFS to 80 MHz idle, light sleep OFF
                    esp32.pm_wake_pins(None)
                    esp32.set_pm(160, 80, False)
                return
            except Exception as e:
                print("PM configure error:", e)
        try:
            if not asleep:
                machine.freq(160_000_000)
            else:
                machine.freq(80_000_000 if (self.state.ble_on or self.state.usb_power) else 40_000_000)
        except Exception:
            pass

    def _signal_wake(self):
        if self._wake_flag is not None:
            self._wake_flag.set()

    def _refresh_battery(self):
        self.state.bat_pct = self.board.pmu.battery_percent()
        self.state.bat_mv = self.board.pmu.battery_mv()
        self.state.charging = self.board.pmu.is_charging()
        self.state.usb_power = self.board.pmu.is_vbus_in()
        if self.ble is not None:
            self.ble.send_battery_stat()

    def _touch_activity(self):
        self._last_activity_ms = time.ticks_ms()
        if self._screen_asleep:
            self._apply_pm(asleep=False)
            self.board.exit_sleep_hw()
            self.board.display.wake()
            self.board.display.set_brightness(self.state.active_brightness())
            if self.ble is not None:
                self.ble.set_low_power(False)
            if self.lora is not None:
                self.lora.set_low_power(False)
            self._screen_asleep = False
            self._screen_dimmed = False
            self._refresh_battery()
            self.state.dirty = True
        elif self._screen_dimmed:
            self.board.display.set_brightness(self.state.active_brightness())
            self._screen_dimmed = False

    def _sleep_screen(self):
        if not self._screen_asleep:
            # Refresh USB VBUS status right before sleeping so battery-only lightsleep is accurate
            try:
                self.state.usb_power = self.board.pmu.is_vbus_in()
            except Exception:
                pass
            self.board.display.sleep()
            self.board.enter_sleep_hw(
                wrist_wake=self.state.wrist_wake_on,
                gnss_active=self.state.gnss_active,
                usb_power=self.state.usb_power,
            )
            if self.ble is not None:
                self.ble.set_low_power(True)
            if self.lora is not None:
                self.lora.set_low_power(True)
            # Arm legacy EXT0/EXT1 wakeups only on stock MicroPython without automatic tickless PM
            if not self._has_auto_pm and not self.state.ble_on and hasattr(self.board, "configure_lightsleep_wake"):
                dio1 = getattr(self.lora, "_dio1_irq_pin", None) if self.lora is not None else None
                self.board.configure_lightsleep_wake(
                    lora_dio1_pin=dio1,
                    wrist_wake=self.state.wrist_wake_on,
                )
            self._screen_asleep = True
            self._screen_dimmed = False
            self._apply_pm(asleep=True)
            gc.collect()

    def _feedback_tap(self):
        # Swipes and taps use haptics only (speaker chimes reserved for LoRa RX & direct messages)
        if self.state.haptics_on:
            self.board.buzz_click()

    def _feedback_alert(self):
        if self.state.haptics_on:
            self.board.buzz_alert()
        if self.state.chimes_on and self.board.speaker is not None:
            self.board.speaker.play_alert(self.state.theme)

    def _manual_announce(self, now, toast_ms=2200):
        ok = False
        try:
            ok = bool(self.lxmf.announce())
        except Exception as e:
            print("Announce error:", e)
        self.state.toast = (
            "ANNOUNCE",
            "Sent on LoRa" if ok else "TX Failed",
            time.ticks_add(now, toast_ms),
        )
        self.state.dirty = True

    def _on_lxmf_message(self, message):
        src = _hex(message.source_hash)[:10] if getattr(message, "source_hash", None) else "unknown"
        title = getattr(message, "title_as_string", lambda: "")() if hasattr(message, "title_as_string") else ""
        body = getattr(message, "content_as_string", lambda: "")() if hasattr(message, "content_as_string") else ""
        if not title and hasattr(message, "title") and message.title:
            title = message.title.decode("utf-8", "replace") if isinstance(message.title, (bytes, bytearray)) else str(message.title)
        if not body and hasattr(message, "content") and message.content:
            body = message.content.decode("utf-8", "replace") if isinstance(message.content, (bytes, bytearray)) else str(message.content)
        print("WATCH ALERT from", src, ":", title, body)
        self.state.add_alert(src, title or ("Msg " + src), body or "(ping)")
        self._signal_wake()
        self._feedback_alert()

    def _on_announce(self, dest_hash, app_data, packet):
        hshort = _hex(dest_hash)[:10]
        name = ""
        if app_data:
            try:
                if isinstance(app_data, (bytes, bytearray)):
                    b0 = app_data[0]
                    # LXMF / RNS msgpack fixarray (0x91..0x9F) or array16 (0xDC)
                    if (0x91 <= b0 <= 0x9F) or b0 == 0xDC:
                        from urns import umsgpack
                        arr = umsgpack.unpackb(app_data)
                        if isinstance(arr, (list, tuple)) and arr and arr[0]:
                            raw = arr[0]
                            name = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
                    else:
                        name = app_data.decode("utf-8", "replace")
                else:
                    name = str(app_data)
            except Exception:
                name = ""
        # Keep printable ASCII only (MicroPython fb.text renders non-ASCII as block glyphs)
        if name:
            name = "".join(c for c in name if 32 <= ord(c) <= 126).strip()
        self.state.record_peer(hshort, name, self.state.last_rssi, self.state.last_snr)

    def _on_time_sync(self, unix_ts, tz_offset_min=None):
        try:
            if tz_offset_min is not None:
                self.state.set_tz_offset_min(tz_offset_min)
            # MicroPython ESP32 epoch is 2000-01-01 (946684800s ahead of Unix epoch)
            tz_h = self.state.effective_tz_offset_hours(getattr(config, "TZ_OFFSET_HOURS", 0))
            tz_s = int(tz_h * 3600)
            mp_ts = int(unix_ts) - 946684800 + tz_s
            if mp_ts > 0:
                old_t = time.time()
                tm = time.gmtime(mp_ts)
                self.board.set_datetime(tm[0], tm[1], tm[2], tm[6], tm[3], tm[4], tm[5])
                delta = time.time() - old_t
                if abs(delta) > 2:
                    for hook in getattr(Transport, "clock_shift_hooks", ()):
                        try:
                            hook(delta)
                        except Exception:
                            pass
                self._ble_time_synced = True
                self.state.dirty = True
                print("BLE KISS time synced -> %04d-%02d-%02d %02d:%02d:%02d" % (
                    tm[0], tm[1], tm[2], tm[3], tm[4], tm[5]
                ))
        except Exception as e:
            print("RTC sync error:", e)

    def _on_local_time_sync(self, yr, mo, dy, wd, hr, mn, sc):
        """Apply local wall-clock time from BLE Current Time Service (0x1805 / 0x2A2B)."""
        try:
            old_t = time.time()
            self.board.set_datetime(yr, mo, dy, wd, hr, mn, sc)
            delta = time.time() - old_t
            if abs(delta) > 2:
                for hook in getattr(Transport, "clock_shift_hooks", ()):
                    try:
                        hook(delta)
                    except Exception:
                        pass
            self._ble_time_synced = True
            self.state.dirty = True
            print("BLE CTS time synced -> %04d-%02d-%02d %02d:%02d:%02d" % (yr, mo, dy, hr, mn, sc))
        except Exception as e:
            print("CTS sync error:", e)

    def setup(self):
        # 0. Boost to 160 MHz for fast boot/crypto/QR (even after soft-reset from 80 MHz)
        self._apply_pm(asleep=False)
        # Ensure Wi-Fi radios are completely powered off (0 mA)
        try:
            import network
            network.WLAN(network.STA_IF).active(False)
            network.WLAN(network.AP_IF).active(False)
        except Exception:
            pass

        # 1. Hardware bring-up & saved UI preferences
        s3_dbg = (self.board.BOARD_NAME == "twatch_s3")
        if s3_dbg:
            print("[S3] WatchApp setup start (mem_free=%d)" % gc.mem_free())
        self.state.load_prefs()
        self.board.init(init_display=True, init_touch=True)
        self.board.display.set_brightness(self.state.active_brightness())
        self.ui = WatchUI(self.board, self.state)
        self.state.bat_pct = self.board.pmu.battery_percent()
        self.state.bat_mv = self.board.pmu.battery_mv()
        self.state.charging = self.board.pmu.is_charging()
        self.state.usb_power = self.board.pmu.is_vbus_in()
        self.ui.render()
        if s3_dbg:
            print("[S3] UI first render OK (bright=%d)" % self.state.active_brightness())

        # 2. Boot uP-reticulum (leaf mode, no background stamp mining, GPS-only clock policy)
        self.rns = Reticulum(loglevel=4)
        self.rns.config["enable_transport"] = False
        self.rns.config["interfaces"] = []
        self.rns.config["stamp_announces"] = False
        self.rns.config["stamp_path_requests"] = False
        # Watch clock rule: strictly GPS-only (disable uP-reticulum LoRa mesh time triangulation)
        self.rns.config["time_sync"] = {"enabled": False}
        self.rns.setup_interfaces()
        Transport.time_sync_enabled = False
        Transport._clock_synced = True

        # 3. Create HybridLoRaInterface combining T-Watch Ultra pins + persisted/default LoRa params
        lora_cfg = self.board.lora_board_config()
        lora_cfg.update(config.LORA_PARAMS)
        if self.state.saved_lora:
            lora_cfg.update(self.state.saved_lora)
            print("Loaded saved LoRa params:", self.state.saved_lora)
        self.lora = HybridLoRaInterface(
            lora_cfg,
            self.state,
            loopback=config.LOOPBACK_BLE_LOCAL,
        )
        self.rns.interfaces.append(self.lora)
        Transport.register_interface(self.lora)

        # 4. Lightweight Watch Ping/Alert Identity + LXMF receive-only destination
        ident = Identity.from_file("/rns/watch_identity")
        if ident is None:
            ident = Identity()
            ident.to_file("/rns/watch_identity")

        self.lxmf = LXMRouter(identity=ident, storagepath="/rns")
        self.dest = self.lxmf.register_delivery_identity(
            ident,
            display_name=config.WATCH_NAME,
        )
        # PROVE_ALL ensures rnprobe pings to Watch_Hash are automatically answered!
        self.dest.set_proof_strategy(Destination.PROVE_ALL)
        self.lxmf.register_delivery_callback(self._on_lxmf_message)
        self.state.watch_hash_hex = _hex(self.dest.hash)
        try:
            from ui import qr
            pub_hex = _hex(ident.get_public_key())
            uri = ("lxma://" + self.state.watch_hash_hex + ":" + pub_hex).encode("ascii")
            self.state.watch_qr = qr.encode(uri)
        except Exception as e:
            print("QR encode error:", e)
        print("WATCH HASH:", self.state.watch_hash_hex)

        # Register passive announce listener for Signal Face heard-peers list
        try:
            Transport.register_announce_handler(self._on_announce)
        except Exception:
            pass

        # 5. Start BLE RNode KISS Bridge (supports both KISS CMD_TIME and standard BLE CTS 0x1805)
        self.ble = RNodeBLEBridge(
            self.state,
            name=config.BLE_NAME,
            on_ble_tx=self.lora.ble_tx,
            on_radio_config=self.lora.apply_rnode_config,
            on_time_sync=self._on_time_sync,
            on_local_time_sync=self._on_local_time_sync,
        )
        self.ble.set_wake_callback(self._signal_wake)
        self.lora.attach_ble(self.ble)
        if self.state.ble_on:
            self.ble.start()
        else:
            self.ble.stop()

        # 6. Enable BHI260AP wrist-raise wake if turned on in preferences (suspend while screen awake)
        if self.state.wrist_wake_on and self.board.imu is not None:
            if self.board.imu.enable() and hasattr(self.board.imu, "suspend"):
                self.board.imu.suspend()

        # Wire hardware button & IMU IRQs to wake _ui_loop instantly from deep idle
        if hasattr(self.board, "set_wake_callback"):
            self.board.set_wake_callback(self._signal_wake)

        gc.threshold(-1)
        gc.collect()
        # Keep 160 MHz while awake for snappy UI/swipe rendering (drops to 80 MHz / lightsleep on sleep)
        self.state.dirty = True
        self.ui.render()
        if s3_dbg:
            print("[S3] WatchApp setup complete (lora=%s ble=%s mem_free=%d)" % (
                self.state.lora_online, self.state.ble_on, gc.mem_free()
            ))
        self._feedback_tap()

    async def _ui_loop(self):
        last_sec = -1
        last_bat_ms = 0
        last_rx_cnt = self.state.rx_count
        while True:
            now = time.ticks_ms()

            # Theme-specific LoRa RX airwave audio (only when awake & CHIMES ON)
            if self.state.rx_count != last_rx_cnt:
                last_rx_cnt = self.state.rx_count
                if not self._screen_asleep and self.state.chimes_on and self.board.speaker is not None:
                    if self.state.theme == "fallout":
                        self.board.speaker.play_geiger_tick(is_tx=False)
                    elif self.state.theme == "oblivion":
                        self.board.speaker.play_drone_rf(is_tx=False)

            # Wake if an alert or pairing PIN arrived
            if self.state.wake_requested:
                self.state.wake_requested = False
                self._touch_activity()

            # Poll BHI260AP wrist-raise wake when screen is asleep
            if self._screen_asleep and self.state.wrist_wake_on and self.board.imu is not None:
                if self.board.imu.poll_wrist_wake():
                    self._touch_activity()

            # Poll buttons (PWR + BOOT) and AXP2101 USB plug/unplug events
            btn = self.board.poll_button()
            if btn in ("pwr_short", "boot_short"):
                if self._screen_asleep:
                    self._touch_activity()
                else:
                    self._sleep_screen()
            elif btn == "vbus_insert":
                if self._screen_asleep:
                    self._touch_activity()
                else:
                    self._refresh_battery()
                    self.state.dirty = True
                self._feedback_tap()
                last_bat_ms = now
            elif btn == "vbus_remove":
                self._refresh_battery()
                last_bat_ms = now
                if self._screen_asleep:
                    try:
                        self.board.pmu.set_sleep_adcs(not self.state.usb_power)
                        self.board.pmu.clear_irqs()
                        self.board._pmu_irq_pending = False
                    except Exception:
                        pass
                    self._apply_pm(asleep=True)
                else:
                    self.state.dirty = True
            elif btn == "boot_long":
                self._touch_activity()
                self._feedback_tap()
                self._manual_announce(now, toast_ms=2500)

            # Poll capacitive touch when screen is awake
            if not self._screen_asleep and self.board.touch is not None:
                g = self.board.touch.poll_gesture()
                if g is not None:
                    kind, tx, ty = g
                    self._touch_activity()
                    if self.state.active_alert is not None:
                        if self.state.toast is not None and kind == GESTURE_TAP:
                            self.state.toast = None
                            self.state.dirty = True
                        elif kind in (GESTURE_LEFT, GESTURE_RIGHT):
                            self.state.close_alert()
                            self._feedback_tap()
                        elif kind == GESTURE_UP:
                            if self.ui.scroll_alert(1):
                                self._feedback_tap()
                        elif kind == GESTURE_DOWN:
                            if self.ui.scroll_alert(-1):
                                self._feedback_tap()
                        elif kind == GESTURE_TAP and self.ui.is_alert_close_tap(tx, ty):
                            self.state.close_alert()
                            self._feedback_tap()
                    elif kind == GESTURE_RIGHT:
                        self.ui.next_face()
                        self._feedback_tap()
                    elif kind == GESTURE_LEFT:
                        self.ui.prev_face()
                        self._feedback_tap()
                    elif kind in (GESTURE_UP, GESTURE_DOWN) and self.ui.face == 0:
                        theme = self.state.cycle_theme()
                        self._feedback_tap()
                        self.state.toast = ("STYLE", theme.upper(), time.ticks_add(now, 1600))
                    elif kind == GESTURE_TAP:
                        if self.state.show_qr:
                            self.state.show_qr = False
                            self.state.dirty = True
                            self._feedback_tap()
                        elif self.state.toast is not None:
                            self.state.toast = None
                            self.state.dirty = True
                        elif self.ui.face == 2:
                            idx = self.ui.handle_alerts_tap(tx, ty)
                            if idx is not None:
                                self.state.open_alert(self.state.alerts[idx])
                                self._feedback_tap()
                            elif ty >= self.board.QR_TAP_Y_MIN and self.state.watch_qr is not None:
                                self.state.show_qr = True
                                self.state.dirty = True
                                self._feedback_tap()
                            else:
                                self.state.mark_all_read()
                        elif self.ui.face in (3, 4):
                            act = self.ui.handle_settings_tap(tx, ty)
                            if act == "toggle_theme":
                                self.state.cycle_theme()
                                self._feedback_tap()
                            elif act == "toggle_ble":
                                on = self.state.toggle_ble()
                                if self.ble is not None:
                                    self.ble.set_enabled(on)
                                self._feedback_tap()
                                self.state.toast = (
                                    "BLE RADIO",
                                    "ON (RNode)" if on else "OFF (Deep Sleep)",
                                    time.ticks_add(now, 2000),
                                )
                            elif act == "toggle_haptics":
                                self.state.toggle_haptics()
                                self._feedback_tap()
                            elif act == "toggle_chimes":
                                self.state.toggle_chimes()
                                self._feedback_tap()
                            elif act == "toggle_wrist":
                                on = self.state.toggle_wrist_wake()
                                if self.board.imu is not None:
                                    if on:
                                        if self.board.imu.enable() and hasattr(self.board.imu, "suspend"):
                                            self.board.imu.suspend()
                                    else:
                                        self.board.imu.disable()
                                self._feedback_tap()
                            elif act == "cycle_brightness":
                                lvl = self.state.cycle_brightness()
                                self.board.display.set_brightness(lvl)
                                self._feedback_tap()
                            elif act == "announce":
                                self._feedback_tap()
                                self._manual_announce(now, toast_ms=2200)
                            elif act == "gps_sync" and self.board.HAS_GNSS:
                                self._feedback_tap()
                                self.state.toast = ("GPS SYNC", "Searching...", time.ticks_add(now, 2500))
                                self.state.dirty = True
                                asyncio.create_task(self._run_gnss_sync(manual=True))

            # Refresh battery: every 2 s awake (dirty only on change), 120 s asleep+BLE connected
            if not self._screen_asleep or self.state.ble_connected:
                bat_period = 120_000 if self._screen_asleep else 2_000
                if time.ticks_diff(now, last_bat_ms) >= bat_period:
                    last_bat_ms = now
                    prev_bat = (self.state.bat_pct, self.state.charging, self.state.usb_power)
                    self._refresh_battery()
                    if not self._screen_asleep and (self.state.bat_pct, self.state.charging, self.state.usb_power) != prev_bat:
                        self.state.dirty = True

            # Auto-sleep AMOLED directly when idle timeout expires (no intermediate dim step)
            if not self._screen_asleep:
                idle = time.ticks_diff(now, self._last_activity_ms)
                if idle >= config.SCREEN_SLEEP_MS and self.state.pairing_pin is None:
                    self._sleep_screen()

            # Tick clock once per second while awake on Clock Face (defer clock tick during active swipe drag)
            touch_down = (
                not self._screen_asleep
                and self.board.touch is not None
                and getattr(self.board.touch, "_down", False)
            )
            if not self._screen_asleep:
                if not touch_down:
                    cur_sec = time.time()
                    if cur_sec != last_sec:
                        last_sec = cur_sec
                        if self.ui.face == 0:
                            self.state.dirty = True
                if self.state.dirty:
                    self.ui.render()

            if not self._screen_asleep:
                await asyncio.sleep_ms(8 if touch_down else 16)
            elif (
                not self._has_auto_pm
                and not self.state.ble_on
                and not self.state.gnss_active
                and not self.state.usb_power
                and hasattr(machine, "lightsleep")
            ):
                # True ESP32-S3 hardware light sleep (~2.1 mA board + ~6.5 mA SX1262 RX = ~8.6 mA -> 5+ days!)
                # Wakes in < 1 ms on LoRa DIO1 (GPIO14), PWR (GPIO7), BOOT (GPIO0), or BHI260 HW wrist-tilt (GPIO8).
                dio1 = getattr(self.lora, "_dio1_irq_pin", None) if self.lora is not None else None
                pmu_pin = getattr(self.board, "_pmu_irq_pin", None)
                boot_pin = getattr(self.board, "boot_btn", None)
                imu_pin = getattr(self.board.imu, "irq", None) if (self.state.wrist_wake_on and self.board.imu is not None and self.board.imu.ready) else None

                lora_busy = (self.lora is not None and self.lora._rx_pending) or (dio1 is not None and dio1.value() == 1)
                pmu_busy = (pmu_pin is not None and pmu_pin.value() == 0)
                boot_busy = (boot_pin is not None and boot_pin.value() == 0)
                imu_busy = (imu_pin is not None and imu_pin.value() == 1)

                if pmu_busy:
                    # Clear stuck/pending PMU IRQ before retrying lightsleep (avoid tight spin)
                    self.board._pmu_irq_pending = True
                    await asyncio.sleep_ms(20)
                    continue
                elif not lora_busy and not boot_busy and not imu_busy and not self.state.wake_requested:
                    # S3 BMA423 needs periodic polling if wrist_wake_on; Ultra BHI260AP uses HW IRQ (full 30s sleep!)
                    need_imu_poll = self.state.wrist_wake_on and (imu_pin is None)
                    sleep_ms = 250 if need_imu_poll else 30_000
                    t0 = time.ticks_ms()
                    slept_ok = True
                    try:
                        machine.lightsleep(sleep_ms)
                    except Exception:
                        slept_ok = False
                    dt = time.ticks_diff(time.ticks_ms(), t0)
                    wr = machine.wake_reason() if hasattr(machine, "wake_reason") else 0
                    # Immediately hand off any LoRa packet that woke us from lightsleep
                    if dio1 is not None and dio1.value() == 1 and self.lora is not None:
                        self.lora._rx_pending = True
                        if self.lora._rx_flag is not None:
                            self.lora._rx_flag.set()
                    # If BOOT button woke us (GPIO wakeup=7 or still held low), wake screen cleanly
                    if boot_pin is not None and (boot_pin.value() == 0 or wr == 7):
                        self.board._boot_pressed = False
                        self.board._boot_event = None
                        self._touch_activity()
                    # Guard against 100% CPU busy-spin if lightsleep failed or returned instantly with no event
                    elif not slept_ok or (
                        dt < 5
                        and (pmu_pin is None or pmu_pin.value() == 1)
                        and (imu_pin is None or imu_pin.value() == 0)
                        and (dio1 is None or dio1.value() == 0)
                    ):
                        await asyncio.sleep_ms(100)
                        continue
                await asyncio.sleep_ms(0)
            else:
                # If plugged into USB while asleep, periodically check if USB was unplugged
                if self.state.usb_power:
                    if time.ticks_diff(now, last_bat_ms) >= 5_000:
                        last_bat_ms = now
                        try:
                            vbus = self.board.pmu.is_vbus_in()
                            if not vbus:
                                self.state.usb_power = False
                                # Transitioning USB -> battery while asleep: gate ADCs off & engage tickless light sleep
                                self.board.pmu.set_sleep_adcs(True)
                                self.board.pmu.clear_irqs()
                                self.board._pmu_irq_pending = False
                                self._apply_pm(asleep=True)
                        except Exception:
                            pass
                # Keep 200 ms polling on S3 BMA423 (no IRQ pin); 5 s event-gated wait on auto-PM (500 ms fallback)
                imu_needs_poll = self.state.wrist_wake_on and getattr(self.board.imu, "irq", None) is None
                wait_ms = 200 if imu_needs_poll else (5_000 if self._has_auto_pm else 500)
                _wait_for_ms = getattr(asyncio, "wait_for_ms", None)
                if self._wake_flag is not None and _wait_for_ms is not None:
                    try:
                        await _wait_for_ms(self._wake_flag.wait(), wait_ms)
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep_ms(wait_ms)

    async def _announce_loop(self):
        # Initial announce 5s after boot
        await asyncio.sleep(5)
        if config.ANNOUNCE_INTERVAL_S > 0:
            while True:
                try:
                    self.lxmf.announce()
                except Exception as e:
                    print("Announce error:", e)
                await asyncio.sleep(config.ANNOUNCE_INTERVAL_S)

    async def _run_gnss_sync(self, manual=False):
        if not self.board.HAS_GNSS or sync_clock_once is None or getattr(self, "_gnss_busy", False):
            return
        self._gnss_busy = True
        self.state.gnss_active = True
        # If screen already fell asleep before boot GNSS started, disable light sleep so UART1 RX never drops bytes
        if self._screen_asleep:
            self._apply_pm(asleep=True)
        synced = False
        try:
            base_timeout = getattr(config, "GNSS_SYNC_TIMEOUT_S", 90)
            timeout_s = max(150, base_timeout) if manual else base_timeout
            synced = await sync_clock_once(
                self.board,
                self.state,
                tz_offset_hours=self.state.effective_tz_offset_hours(getattr(config, "TZ_OFFSET_HOURS", 2)),
                timeout_s=timeout_s,
            )
            if manual and not synced:
                self.state.toast = (
                    "GPS SYNC",
                    "No fix %d sat" % self.state.gnss_sats,
                    time.ticks_add(time.ticks_ms(), 3000),
                )
                self.state.dirty = True
        except Exception as e:
            print("GNSS sync error:", e)
            self.board.pmu.set_ldo("BLDO1", 3300, False)
            if manual:
                self.state.toast = ("GPS SYNC", "Sync error", time.ticks_add(time.ticks_ms(), 3000))
                self.state.dirty = True
        finally:
            self._gnss_busy = False
            self.state.gnss_active = False
            self.state.dirty = True
            # If screen fell asleep during GNSS sync, re-gate DRV2605 (buzz_click), BLDO1, & re-engage PM
            if self._screen_asleep:
                self.board.enter_sleep_hw(
                    wrist_wake=self.state.wrist_wake_on,
                    gnss_active=False,
                    usb_power=self.state.usb_power,
                )
                self._apply_pm(asleep=True)

    async def _gnss_boot_sync(self):
        if self.board.HAS_GNSS and getattr(config, "GNSS_SYNC_ON_BOOT", True):
            await asyncio.sleep(10)
            # Skip redundant 90s GPS burn if hardware RTC or BLE already set a valid clock (>= 2026)
            try:
                yr = time.localtime()[0]
            except Exception:
                yr = 2000
            if not self._ble_time_synced and yr < 2026:
                await self._run_gnss_sync()

    async def run(self):
        self.setup()
        tasks = [
            self.rns.run(),
            self.ble.run(),
            self._ui_loop(),
            self._announce_loop(),
        ]
        if self.board.HAS_GNSS:
            tasks.append(self._gnss_boot_sync())
        await asyncio.gather(*tasks)


def _show_fatal_on_screen(app, err):
    try:
        disp = getattr(getattr(app, "board", None), "display", None)
        if disp is None or getattr(disp, "fb", None) is None:
            return
        fb = disp.fb
        fb.fill(0)
        msg = "BOOT ERROR: " + repr(err)
        scale = 1 if disp.width <= 240 else 2
        chars = max(16, (disp.width - 20) // (8 * scale))
        y = 20 if disp.width <= 240 else 80
        x = 10 if disp.width <= 240 else 30
        for i in range(0, len(msg), chars):
            line = msg[i:i + chars]
            if scale == 1:
                fb.text(line, x, y, 0xFFFF)
            else:
                from ui.gfx import draw_text
                draw_text(fb, line, x, y, 0xFFFF, scale)
            y += 12 * scale
            if y > disp.height - 20:
                break
        disp.flush()
    except Exception:
        pass


def start():
    if WatchBoard.HAS_BOOT_BTN:
        # Hold BOOT (GPIO0) right after reset to stay in MicroPython REPL (safe mode)
        if machine.Pin(0, machine.Pin.IN, machine.Pin.PULL_UP).value() == 0:
            print("SAFE MODE (BOOT held) - skipping WatchApp")
            return
    app = None
    try:
        app = WatchApp()
        asyncio.run(app.run())
    except Exception as e:
        print("FATAL WATCH ERROR:", repr(e))
        if hasattr(sys, "print_exception"):
            sys.print_exception(e)
        _show_fatal_on_screen(app, e)
        raise


if __name__ == "__main__":
    start()
