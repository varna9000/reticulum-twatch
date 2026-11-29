"""Shared reactive state for Reticulum T-Watch Ultra."""

import json
import time

PREFS_PATH = "/rns/watch_prefs.json"
THEMES = ("oblivion", "fallout", "classic")
BRIGHTNESS_LEVELS = (90, 180, 255)
BRIGHTNESS_NAMES = ("LOW", "MED", "HIGH")


class WatchState:
    def __init__(self):
        # UI & radio preferences (persisted in /rns/watch_prefs.json)
        self.theme = "fallout"
        self.brightness_idx = 1  # MED (180)
        self.haptics_on = True
        self.chimes_on = True
        self.wrist_wake_on = True
        self.ble_on = True
        self.saved_lora = None   # dict of last phone-pushed LoRa params
        self.tz_offset_min = None  # optional signed UTC offset in minutes from BLE CMD_TIME

        # Identity
        self.watch_name = "T-Watch"
        self.watch_hash_hex = ""
        self.watch_qr = None     # cached 49x49 QR bytearray for lxma:// URI
        self.show_qr = False     # full-screen Watch ID QR modal toggle

        # BLE RNode bridge state
        self.ble_name = "RNode TWatch"
        self.ble_connected = False
        self.ble_radio_on = False
        self.pairing_pin = None  # int 0..999999 while pairing

        # LoRa radio state & telemetry
        self.lora_online = False
        self.freq_khz = 868800
        self.bw = "125"
        self.sf = 8
        self.cr = 5
        self.tx_power = 14
        self.noise_floor = -115
        self.last_rssi = None
        self.last_snr = None
        self.rssi_history = []  # last 32 RSSI ints
        self.rx_count = 0
        self.tx_count = 0
        self.last_rx_ms = 0
        self.last_tx_ms = 0

        # Heard announces: list of (hash_short, name, rssi, snr, ts_sec)
        self.heard_peers = []

        # Direct pings / LXMF alerts to Watch_Hash:
        # list of dict {sender, title, body, ts, unread}
        self.alerts = []
        self.unread_count = 0
        self.active_alert = None  # currently opened full-screen alert dict, or None
        self.alert_scroll = 0     # top visible line index in full-screen alert view

        # Active modal toast: (title, body, expire_ticks_ms) or None
        self.toast = None

        # Battery & GNSS status cache
        self.bat_pct = 100
        self.bat_mv = 4000
        self.charging = False
        self.usb_power = False
        self.gnss_active = False
        self.gnss_sats = 0
        self.gnss_synced = False

        # UI redraw flag
        self.dirty = True
        self.wake_requested = False

    def record_rx(self, rssi, snr):
        self.rx_count += 1
        self.last_rx_ms = time.ticks_ms()
        if rssi is not None:
            self.last_rssi = int(rssi)
            self.rssi_history.append(self.last_rssi)
            if len(self.rssi_history) > 32:
                self.rssi_history.pop(0)
        if snr is not None:
            self.last_snr = snr
        self.dirty = True

    def record_tx(self):
        self.tx_count += 1
        self.last_tx_ms = time.ticks_ms()
        self.dirty = True

    def record_peer(self, hash_short, name, rssi, snr):
        ts = time.time()
        # Update existing or prepend
        for i, p in enumerate(self.heard_peers):
            if p[0] == hash_short:
                self.heard_peers.pop(i)
                break
        self.heard_peers.insert(0, (hash_short, name or hash_short, rssi, snr, ts))
        if len(self.heard_peers) > 10:
            self.heard_peers.pop()
        self.dirty = True

    def add_alert(self, sender, title, body):
        self.alerts.insert(0, {
            "sender": sender,
            "title": title,
            "body": body,
            "ts": time.time(),
            "unread": True,
        })
        if len(self.alerts) > 16:
            self.alerts.pop()
        self.unread_count = sum(1 for a in self.alerts if a["unread"])
        self.toast = (title or sender, body, time.ticks_add(time.ticks_ms(), 6000))
        self.dirty = True
        self.wake_requested = True

    def mark_all_read(self):
        for a in self.alerts:
            a["unread"] = False
        self.unread_count = 0
        self.dirty = True

    def open_alert(self, alert):
        if alert is None:
            return
        alert["unread"] = False
        self.unread_count = sum(1 for a in self.alerts if a["unread"])
        self.active_alert = alert
        self.alert_scroll = 0
        self.dirty = True

    def close_alert(self):
        if self.active_alert is not None:
            self.active_alert = None
            self.alert_scroll = 0
            self.dirty = True

    def scroll_alert(self, delta, max_scroll):
        if self.active_alert is None:
            return False
        new_pos = max(0, min(max_scroll, self.alert_scroll + delta))
        if new_pos != self.alert_scroll:
            self.alert_scroll = new_pos
            self.dirty = True
            return True
        return False

    def cycle_theme(self):
        idx = (THEMES.index(self.theme) + 1) % len(THEMES) if self.theme in THEMES else 0
        self.theme = THEMES[idx]
        self.save_prefs()
        self.dirty = True
        return self.theme

    def cycle_brightness(self):
        self.brightness_idx = (self.brightness_idx + 1) % len(BRIGHTNESS_LEVELS)
        self.save_prefs()
        self.dirty = True
        return BRIGHTNESS_LEVELS[self.brightness_idx]

    def active_brightness(self):
        return BRIGHTNESS_LEVELS[self.brightness_idx % len(BRIGHTNESS_LEVELS)]

    def toggle_haptics(self):
        self.haptics_on = not self.haptics_on
        self.save_prefs()
        self.dirty = True
        return self.haptics_on

    def toggle_chimes(self):
        self.chimes_on = not self.chimes_on
        self.save_prefs()
        self.dirty = True
        return self.chimes_on

    def toggle_wrist_wake(self):
        self.wrist_wake_on = not self.wrist_wake_on
        self.save_prefs()
        self.dirty = True
        return self.wrist_wake_on

    def toggle_ble(self):
        self.ble_on = not self.ble_on
        self.save_prefs()
        self.dirty = True
        return self.ble_on

    def set_tz_offset_min(self, minutes):
        minutes = max(-720, min(840, int(minutes)))
        if self.tz_offset_min != minutes:
            self.tz_offset_min = minutes
            self.save_prefs()

    def effective_tz_offset_hours(self, default_hours=2):
        if self.tz_offset_min is not None:
            return self.tz_offset_min / 60.0
        return default_hours

    def save_lora_params(self, freq_khz, bw, sf, coding_rate, tx_power):
        self.saved_lora = {
            "freq_khz": freq_khz,
            "bw": str(bw),
            "sf": int(sf),
            "coding_rate": int(coding_rate),
            "tx_power": int(tx_power),
        }
        self.save_prefs()

    def load_prefs(self):
        try:
            with open(PREFS_PATH, "r") as f:
                d = json.load(f)
            if d.get("theme") in THEMES:
                self.theme = d["theme"]
            bi = d.get("brightness_idx")
            if isinstance(bi, int) and 0 <= bi < len(BRIGHTNESS_LEVELS):
                self.brightness_idx = bi
            if isinstance(d.get("haptics_on"), bool):
                self.haptics_on = d["haptics_on"]
            if isinstance(d.get("chimes_on"), bool):
                self.chimes_on = d["chimes_on"]
            if isinstance(d.get("wrist_wake_on"), bool):
                self.wrist_wake_on = d["wrist_wake_on"]
            if isinstance(d.get("ble_on"), bool):
                self.ble_on = d["ble_on"]
            lora = d.get("lora")
            if isinstance(lora, dict) and "freq_khz" in lora:
                self.saved_lora = lora
            tzm = d.get("tz_offset_min")
            if isinstance(tzm, int) and -720 <= tzm <= 840:
                self.tz_offset_min = tzm
        except Exception:
            pass

    def save_prefs(self):
        try:
            payload = {
                "theme": self.theme,
                "brightness_idx": self.brightness_idx,
                "haptics_on": self.haptics_on,
                "chimes_on": self.chimes_on,
                "wrist_wake_on": self.wrist_wake_on,
                "ble_on": self.ble_on,
            }
            if self.saved_lora is not None:
                payload["lora"] = self.saved_lora
            if self.tz_offset_min is not None:
                payload["tz_offset_min"] = self.tz_offset_min
            with open(PREFS_PATH, "w") as f:
                json.dump(payload, f)
        except Exception:
            pass
