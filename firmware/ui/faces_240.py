"""Watch faces for 240x240 square ST7789 IPS display (LilyGO T-Watch-S3).

Supports all 3 themes (Fallout Pip-Boy 3000, Oblivion HUD, Classic), 4 pages
(STAT/Clock, RF/Signal, MSG/Alerts, CFG/Settings), QR code ID card, pairing PIN,
and alert toasts. Ultra-only controls (such as GPS SYNC) are omitted.
"""

import time
from ui.colors import (
    BLACK, WHITE, RED, GREEN, BLUE, CYAN, AMBER, GRAY, DGRAY,
    ICE, TEAL, DIM_HUD, OB_AMBER,
    PIP_HI, PIP_BRIGHT, PIP_MID, PIP_DARK, PIP_BG, PIP_WARN, PIP_RAD,
)
from app.state import BRIGHTNESS_NAMES
from .gfx import (
    draw_text,
    draw_text_centered,
    wrap_text,
    draw_big_digit,
    draw_card,
    draw_page_dots,
    draw_sparkline,
    draw_circle,
    draw_orbital_ticks,
    draw_hud_brackets,
    draw_pip_box,
    draw_pip_bar,
    draw_scanlines,
    draw_qr,
)

_WDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
_MONTHS = ("", "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _draw_clock_240(fb, hhmm, x, y, color=WHITE, colon_color=None, thin=False):
    """Draw 'HH:MM' in crisp 7-segment digits sized for 240x240 (total width ~202px, height 68px)."""
    w, h = (40, 66) if thin else (42, 68)
    t = 4 if thin else 8
    cx = x
    cc = color if colon_color is None else colon_color
    for ch in hhmm:
        if ch == ":":
            r = 4 if thin else 6
            fb.fill_rect(cx + 5, y + h // 3 - r // 2, r, r, cc)
            fb.fill_rect(cx + 5, y + (2 * h) // 3 - r // 2, r, r, cc)
            cx += 16
        else:
            draw_big_digit(fb, ch, cx, y, w, h, t, color)
            cx += w + 6


def _draw_pip_tabs_240(fb, active_idx):
    """Draw compact 5-tab Pip-Boy 3000 top bar across x=6..234, y=4..24."""
    tabs = ("CLK", "RF", "MSG", "CFG", "PWR")
    widths = (42, 34, 42, 42, 42)
    tx = 11
    y_line = 22
    fb.hline(6, y_line, 228, PIP_MID)
    for i, label in enumerate(tabs):
        tw = widths[i]
        if i == active_idx:
            fb.fill_rect(tx + 1, 5, tw - 2, y_line - 5, PIP_BG)
            fb.hline(tx, 4, tw, PIP_BRIGHT)
            fb.vline(tx, 4, y_line - 4, PIP_BRIGHT)
            fb.vline(tx + tw - 1, 4, y_line - 4, PIP_BRIGHT)
            fb.hline(tx + 1, y_line, tw - 2, BLACK)
            draw_text(fb, label, tx + (tw - len(label) * 8) // 2, 10, PIP_WARN, 1)
        else:
            draw_text(fb, label, tx + (tw - len(label) * 8) // 2, 10, PIP_MID, 1)
        tx += tw + 4


def _draw_bat_mini(fb, x, y, pct, charging=False, usb_power=False, fg=WHITE):
    plugged = charging or usb_power
    col = AMBER if plugged else (RED if pct < 20 else GREEN)
    fb.rect(x, y + 1, 22, 11, AMBER if plugged else fg)
    fb.fill_rect(x + 22, y + 4, 2, 5, AMBER if plugged else fg)
    fw = max(2, int((18 * max(0, min(100, pct))) / 100))
    fb.fill_rect(x + 2, y + 3, fw, 7, col)
    lbl = ("+%d%%" % pct) if plugged else ("%d%%" % pct)
    draw_text(fb, lbl, x + 28, y + 3, AMBER if plugged else fg, 1)


class WatchUI:
    def __init__(self, board, state):
        self.board = board
        self.state = state
        self.face = 0  # 0=Clock, 1=Signal, 2=Alerts, 3=Display/Audio CFG, 4=Power/RF PWR
        self.num_faces = 5

    def next_face(self):
        self.face = (self.face + 1) % self.num_faces
        if self.face == 2:
            self.state.mark_all_read()
        self.state.dirty = True

    def prev_face(self):
        self.face = (self.face - 1) % self.num_faces
        if self.face == 2:
            self.state.mark_all_read()
        self.state.dirty = True

    ALERT_LINE_CHARS = 26
    ALERT_VISIBLE_LINES = 13
    ALERT_SCROLL_STEP = 5

    def handle_alerts_tap(self, x, y):
        if self.face != 2 or not self.state.alerts:
            return None
        if 10 <= x <= 230:
            for i in range(min(3, len(self.state.alerts))):
                top = 32 + i * 48
                if top <= y <= top + 44:
                    return i
        return None

    def is_alert_close_tap(self, x, y):
        return y >= 192

    def alert_wrapped_lines(self, alert):
        body = (alert.get("body") or "") if isinstance(alert, dict) else ""
        return wrap_text(body if body else "(empty)", self.ALERT_LINE_CHARS)

    def scroll_alert(self, direction):
        alert = self.state.active_alert
        if alert is None:
            return False
        lines = self.alert_wrapped_lines(alert)
        max_scroll = max(0, len(lines) - self.ALERT_VISIBLE_LINES)
        return self.state.scroll_alert(direction * self.ALERT_SCROLL_STEP, max_scroll)

    def handle_settings_tap(self, x, y):
        if self.face == 3:
            if 34 <= y <= 82:
                return "toggle_theme"
            if 92 <= y <= 146:
                return "toggle_haptics" if x < 120 else "toggle_chimes"
            if 156 <= y <= 206:
                return "cycle_brightness"
        elif self.face == 4:
            if 34 <= y <= 94:
                return "toggle_ble" if x < 120 else "toggle_wrist"
            if 106 <= y <= 162:
                return "announce"
        return None

    def _dots(self, fb, idx):
        th = self.state.theme
        if th == "fallout":
            draw_page_dots(fb, idx, self.num_faces, cy=231, width=240, active_col=PIP_WARN, inactive_col=PIP_DARK)
        elif th == "oblivion":
            draw_page_dots(fb, idx, self.num_faces, cy=231, width=240, active_col=ICE, inactive_col=DIM_HUD)
        else:
            draw_page_dots(fb, idx, self.num_faces, cy=231, width=240, active_col=CYAN, inactive_col=GRAY)

    def render(self):
        fb = self.board.display.fb
        fb.fill(BLACK)

        if self.state.show_qr and self.state.watch_qr is not None:
            self._render_qr_screen(fb)
        elif self.state.active_alert is not None:
            self._render_alert_detail(fb, self.state.active_alert)
        elif self.face == 0:
            if self.state.theme == "oblivion":
                self._render_clock_oblivion(fb)
            elif self.state.theme == "fallout":
                self._render_clock_fallout(fb)
            else:
                self._render_clock_classic(fb)
        elif self.face == 1:
            self._render_signal(fb)
        elif self.face == 2:
            self._render_alerts(fb)
        elif self.face == 3:
            self._render_settings_ui(fb)
        else:
            self._render_settings_pwr(fb)

        if self.state.pairing_pin is not None:
            self._render_pairing_pin(fb, self.state.pairing_pin)
        elif self.state.toast is not None:
            title, body, exp = self.state.toast
            if time.ticks_diff(exp, time.ticks_ms()) > 0:
                self._render_toast(fb, title, body)
            else:
                self.state.toast = None

        self.board.display.flush()
        self.state.dirty = False

    def _get_datetime(self):
        try:
            return self.board.rtc.datetime()
        except Exception:
            tm = time.localtime()
            return (tm[0], tm[1], tm[2], tm[6], tm[3], tm[4], tm[5])

    # =========================================================================
    # FACE 0A: FALLOUT PIP-BOY 3000 (240x240)
    # =========================================================================
    def _render_clock_fallout(self, fb):
        st = self.state
        yr, mo, dy, wd, hr, mn, sc = self._get_datetime()
        _draw_pip_tabs_240(fb, 0)

        # Clock frame
        draw_pip_box(fb, 8, 30, 224, 96, PIP_MID)
        _draw_clock_240(fb, "%02d:%02d" % (hr, mn), 19, 38, PIP_HI, colon_color=PIP_WARN)
        draw_scanlines(fb, 12, 38, 216, 68, step=6)

        wday_s = _WDAYS[wd % 7] if 0 <= wd <= 6 else "---"
        mon_s = _MONTHS[mo] if 1 <= mo <= 12 else "---"
        draw_text(fb, "%s %02d %s" % (wday_s, dy, mon_s), 16, 112, PIP_BRIGHT, 1)
        draw_text(fb, ":%02d" % sc, 198, 112, PIP_WARN, 1)

        # Power / Link telemetry bars
        plugged = st.charging or st.usb_power
        pwr_lbl = ("CHG %d%%" if st.charging else ("USB %d%%" if st.usb_power else "PWR %d%%")) % st.bat_pct
        pwr_col = PIP_WARN if plugged else (PIP_RAD if st.bat_pct < 20 else PIP_BRIGHT)
        draw_text(fb, pwr_lbl, 10, 134, pwr_col, 1)
        draw_pip_bar(fb, 88, 134, 142, 9, st.bat_pct / 100.0,
                     col_on=PIP_WARN if plugged else PIP_BRIGHT,
                     col_off=PIP_DARK, segs=10, gradient=not plugged)

        ble_lbl = "LINK OK" if st.ble_connected else "BLE ADV"
        ble_col = PIP_BRIGHT if st.ble_connected else PIP_WARN
        draw_text(fb, ble_lbl, 10, 150, ble_col, 1)
        rf_s = "%.1fM SF%d" % (st.freq_khz / 1000.0, st.sf)
        draw_text(fb, rf_s, 124, 150, PIP_BRIGHT, 1)

        # Bottom card (tap for QR)
        draw_pip_box(fb, 8, 168, 224, 52, PIP_MID)
        draw_text(fb, "ID " + (st.watch_hash_hex[:12] if st.watch_hash_hex else "..."), 16, 178, PIP_HI, 1)
        draw_text(fb, "TAP FOR QR  RX:%d TX:%d" % (st.rx_count, st.tx_count), 16, 196, PIP_MID, 1)

        self._dots(fb, 0)

    # =========================================================================
    # FACE 0B: OBLIVION HUD (240x240)
    # =========================================================================
    def _render_clock_oblivion(self, fb):
        st = self.state
        yr, mo, dy, wd, hr, mn, sc = self._get_datetime()

        # Subtle orbital ring behind clock
        draw_circle(fb, 120, 92, 74, DIM_HUD)
        draw_orbital_ticks(fb, 120, 92, 66, 74, 30, DIM_HUD, active_idx=sc // 2, active_col=ICE)

        # Top telemetry strip
        ble_col = ICE if st.ble_connected else OB_AMBER
        draw_text(fb, "BLE" if st.ble_connected else "ADV", 10, 8, ble_col, 1)
        _draw_bat_mini(fb, 162, 6, st.bat_pct, st.charging, st.usb_power, fg=ICE)

        # Sleek thin digits centered
        _draw_clock_240(fb, "%02d:%02d" % (hr, mn), 22, 58, WHITE, colon_color=ICE, thin=True)
        wday_s = _WDAYS[wd % 7] if 0 <= wd <= 6 else "---"
        mon_s = _MONTHS[mo] if 1 <= mo <= 12 else "---"
        draw_text_centered(fb, "%s %02d %s  :%02d" % (wday_s, dy, mon_s, sc), 132, ICE, 1, width=240)

        # Bottom HUD bracket card (tap for QR)
        draw_hud_brackets(fb, 10, 166, 220, 52, TEAL, arm=12)
        draw_text(fb, "%.1fMHz SF%d" % (st.freq_khz / 1000.0, st.sf), 20, 175, ICE, 1)
        draw_text(fb, "ID:" + (st.watch_hash_hex[:12] if st.watch_hash_hex else "...") + " [QR]", 20, 194, TEAL, 1)

        self._dots(fb, 0)

    # =========================================================================
    # FACE 0C: CLASSIC DARK (240x240)
    # =========================================================================
    def _render_clock_classic(self, fb):
        st = self.state
        yr, mo, dy, wd, hr, mn, sc = self._get_datetime()

        ble_col = BLUE if st.ble_connected else GRAY
        draw_text(fb, "BLE OK" if st.ble_connected else "BLE ADV", 10, 8, ble_col, 1)
        _draw_bat_mini(fb, 162, 6, st.bat_pct, st.charging, st.usb_power, fg=WHITE)

        _draw_clock_240(fb, "%02d:%02d" % (hr, mn), 19, 44, WHITE, colon_color=CYAN)
        wday_s = _WDAYS[wd % 7] if 0 <= wd <= 6 else "---"
        mon_s = _MONTHS[mo] if 1 <= mo <= 12 else "---"
        draw_text_centered(fb, "%s %02d %s  :%02d" % (wday_s, dy, mon_s, sc), 122, GRAY, 1, width=240)

        draw_card(fb, 10, 146, 220, 24, DGRAY, CYAN)
        draw_text_centered(fb, "%.1fMHz SF%d BW%s" % (st.freq_khz / 1000.0, st.sf, st.bw), 154, WHITE, 1, width=240)

        draw_card(fb, 10, 176, 220, 42, DGRAY, GRAY)
        draw_text(fb, "ID " + (st.watch_hash_hex[:14] if st.watch_hash_hex else "..."), 18, 184, CYAN, 1)
        draw_text(fb, "Tap bottom for QR code", 18, 200, GRAY, 1)

        self._dots(fb, 0)

    # =========================================================================
    # FACE 1: LORA SIGNAL & PEERS (240x240)
    # =========================================================================
    def _render_signal(self, fb):
        st = self.state
        th = st.theme
        if th == "fallout":
            _draw_pip_tabs_240(fb, 1)
            c_hi, c_mid, c_accent = PIP_HI, PIP_MID, PIP_WARN
        elif th == "oblivion":
            draw_text_centered(fb, "RF TELEMETRY", 8, ICE, 1, width=240)
            fb.hline(10, 22, 220, TEAL)
            c_hi, c_mid, c_accent = WHITE, TEAL, ICE
        else:
            draw_text_centered(fb, "LORA SIGNAL", 8, CYAN, 1, width=240)
            fb.hline(10, 22, 220, DGRAY)
            c_hi, c_mid, c_accent = WHITE, GRAY, CYAN

        rssi_s = ("%d" % st.last_rssi) if st.last_rssi is not None else "--"
        snr_s = ("%.1f" % st.last_snr) if st.last_snr is not None else "--"
        draw_text(fb, "RSSI", 12, 30, c_mid, 1)
        draw_text(fb, rssi_s, 12, 42, c_hi, 2)
        draw_text(fb, "SNR", 132, 30, c_mid, 1)
        draw_text(fb, snr_s, 132, 42, c_accent, 2)

        nf_s = ("NF %ddBm" % st.noise_floor) if st.noise_floor is not None else "NF --"
        draw_text(fb, "%s  RX:%d TX:%d" % (nf_s, st.rx_count, st.tx_count), 12, 66, c_mid, 1)

        # Sparkline
        mono = PIP_BRIGHT if th == "fallout" else (ICE if th == "oblivion" else None)
        draw_sparkline(fb, 10, 80, 220, 56, st.rssi_history, mono_col=mono, border_col=c_mid)

        # Heard peers
        draw_text(fb, "PEERS (%d)" % len(st.heard_peers), 12, 144, c_accent, 1)
        if not st.heard_peers:
            draw_text(fb, "Listening on %.1fMHz..." % (st.freq_khz / 1000.0), 12, 162, c_mid, 1)
        else:
            y = 158
            for peer in st.heard_peers[:3]:
                hshort, name, prssi = peer[0], peer[1], peer[2]
                lbl = (name if name else hshort)[:16]
                draw_text(fb, lbl, 12, y, c_hi, 1)
                if prssi is not None:
                    draw_text(fb, "%ddBm" % prssi, 176, y, c_accent, 1)
                y += 20

        self._dots(fb, 1)

    # =========================================================================
    # FACE 2: DIRECT ALERTS & WATCH ID (240x240)
    # =========================================================================
    def _render_alerts(self, fb):
        st = self.state
        th = st.theme
        if th == "fallout":
            _draw_pip_tabs_240(fb, 2)
            c_hi, c_mid, c_accent = PIP_HI, PIP_MID, PIP_WARN
        elif th == "oblivion":
            draw_text_centered(fb, "MESSAGES", 8, ICE, 1, width=240)
            fb.hline(10, 22, 220, TEAL)
            c_hi, c_mid, c_accent = WHITE, TEAL, ICE
        else:
            draw_text_centered(fb, "WATCH ALERTS", 8, CYAN, 1, width=240)
            fb.hline(10, 22, 220, DGRAY)
            c_hi, c_mid, c_accent = WHITE, GRAY, CYAN

        if not st.alerts:
            draw_text_centered(fb, "No direct alerts", 76, c_mid, 1, width=240)
            draw_text_centered(fb, "rnprobe / LXMF ready", 94, c_mid, 1, width=240)
        else:
            y = 32
            for item in st.alerts[:3]:
                fb.rect(10, y, 220, 44, c_mid)
                draw_text(fb, (item.get("title") or item.get("sender") or "")[:24], 16, y + 6, c_accent, 1)
                raw_body = (item.get("body") or "").replace("\r", " ").replace("\n", " ")
                body = (raw_body[:22] + "..") if len(raw_body) > 24 else raw_body
                draw_text(fb, body, 16, y + 24, c_hi, 1)
                y += 48

        # Bottom Watch ID card (tap for QR)
        fb.rect(10, 178, 220, 42, c_accent)
        draw_text(fb, "WATCH HASH (TAP QR)", 16, 185, c_accent, 1)
        draw_text(fb, (st.watch_hash_hex or "...")[:24], 16, 202, c_hi, 1)

        self._dots(fb, 2)

    def _render_alert_detail(self, fb, alert):
        st = self.state
        th = st.theme
        if th == "fallout":
            c_hi, c_mid, c_accent, c_track = PIP_HI, PIP_MID, PIP_WARN, PIP_DARK
        elif th == "oblivion":
            c_hi, c_mid, c_accent, c_track = WHITE, TEAL, ICE, DIM_HUD
        else:
            c_hi, c_mid, c_accent, c_track = WHITE, GRAY, CYAN, DGRAY

        lines = self.alert_wrapped_lines(alert)
        total = len(lines)
        vis = self.ALERT_VISIBLE_LINES
        max_scroll = max(0, total - vis)
        scroll = max(0, min(max_scroll, st.alert_scroll))
        st.alert_scroll = scroll

        # Header
        hdr = (alert.get("title") or alert.get("sender") or "MESSAGE")[:20]
        draw_text(fb, hdr, 8, 6, c_accent, 1)
        if total > vis:
            pos = "%d/%d" % (scroll + 1, total)
            draw_text(fb, pos, max(168, 232 - len(pos) * 8), 6, c_mid, 1)
        fb.hline(6, 18, 228, c_mid)

        # Body area (y=22..188), frameless
        y = 26
        for line in lines[scroll:scroll + vis]:
            if line:
                draw_text(fb, line, 10, y, c_hi, 1)
            y += 12

        # Scrollbar when scrollable
        if total > vis:
            track_x, track_y, track_w, track_h = 230, 24, 3, 160
            fb.fill_rect(track_x, track_y, track_w, track_h, c_track)
            thumb_h = max(14, (track_h * vis) // total)
            thumb_y = track_y + ((track_h - thumb_h) * scroll) // max_scroll
            fb.fill_rect(track_x, thumb_y, track_w, thumb_h, c_accent)

        # Bottom CLOSE button (y=196..232)
        fb.hline(6, 190, 228, c_track)
        fb.rect(50, 196, 140, 34, c_accent)
        draw_text_centered(fb, "CLOSE", 205, c_hi, 2, width=240)

    # =========================================================================
    # FACE 3: CFG — DISPLAY & AUDIO (240x240)
    # =========================================================================
    def _render_settings_ui(self, fb):
        st = self.state
        th = st.theme
        if th == "fallout":
            _draw_pip_tabs_240(fb, 3)
            c_hi, c_mid, c_accent = PIP_HI, PIP_MID, PIP_WARN
        elif th == "oblivion":
            draw_text_centered(fb, "DISPLAY CONFIG", 8, ICE, 1, width=240)
            fb.hline(10, 22, 220, TEAL)
            c_hi, c_mid, c_accent = WHITE, TEAL, ICE
        else:
            draw_text_centered(fb, "DISPLAY", 8, CYAN, 1, width=240)
            fb.hline(10, 22, 220, DGRAY)
            c_hi, c_mid, c_accent = WHITE, GRAY, CYAN

        def _tile(x, y, w, h, title, val, active=True):
            col = c_accent if active else c_mid
            fb.rect(x, y, w, h, col)
            draw_text(fb, title, x + 8, y + 8, c_mid, 1)
            draw_text(fb, val, x + 8, y + 26, c_hi if active else c_mid, 2)

        _tile(10, 34, 220, 48, "WATCH THEME", st.theme.upper(), True)
        _tile(10, 92, 106, 54, "HAPTICS", "ON" if st.haptics_on else "OFF", st.haptics_on)
        _tile(124, 92, 106, 54, "CHIMES", "ON" if st.chimes_on else "OFF", st.chimes_on)
        _tile(10, 156, 220, 50, "BRIGHTNESS", BRIGHTNESS_NAMES[st.brightness_idx], True)

        self._dots(fb, 3)

    # =========================================================================
    # FACE 4: PWR — POWER & RADIO (240x240, BLE TOGGLE + WRIST + ANNOUNCE)
    # =========================================================================
    def _render_settings_pwr(self, fb):
        st = self.state
        th = st.theme
        if th == "fallout":
            _draw_pip_tabs_240(fb, 4)
            c_hi, c_mid, c_accent = PIP_HI, PIP_MID, PIP_WARN
        elif th == "oblivion":
            draw_text_centered(fb, "POWER & RF", 8, ICE, 1, width=240)
            fb.hline(10, 22, 220, TEAL)
            c_hi, c_mid, c_accent = WHITE, TEAL, ICE
        else:
            draw_text_centered(fb, "POWER & RF", 8, CYAN, 1, width=240)
            fb.hline(10, 22, 220, DGRAY)
            c_hi, c_mid, c_accent = WHITE, GRAY, CYAN

        def _tile(x, y, w, h, title, val, active=True):
            col = c_accent if active else c_mid
            fb.rect(x, y, w, h, col)
            draw_text(fb, title, x + 8, y + 10, c_mid, 1)
            draw_text(fb, val, x + 8, y + 30, c_hi if active else c_mid, 2)

        _tile(10, 34, 106, 60, "BLE RADIO", "ON" if st.ble_on else "OFF", st.ble_on)
        _tile(124, 34, 106, 60, "WRIST WAKE", "ON" if st.wrist_wake_on else "OFF", st.wrist_wake_on)

        # Full-width ANNOUNCE action (no GPS SYNC on T-Watch-S3)
        fb.rect(10, 106, 220, 56, c_accent)
        draw_text(fb, "LORA MESH", 18, 114, c_mid, 1)
        draw_text_centered(fb, "SEND ANNOUNCE", 134, c_hi, 2, width=240)

        if not st.ble_on:
            draw_text_centered(fb, "BLE OFF = DEEP SLEEP", 176, c_accent, 1, width=240)
            draw_text_centered(fb, "LoRa RX stays live", 194, c_mid, 1, width=240)
        else:
            draw_text_centered(fb, "BLE ON = RNODE MODE", 176, c_mid, 1, width=240)
            draw_text_centered(fb, "Turn OFF for max bat", 194, c_mid, 1, width=240)

        self._dots(fb, 4)

    # =========================================================================
    # FULL-SCREEN QR & MODALS (240x240)
    # =========================================================================
    def _render_qr_screen(self, fb):
        # 49*4 = 196px + 16px quiet = 212x212 centered at (120, 110)
        draw_qr(fb, self.state.watch_qr, cx=120, cy=110, scale=4, quiet=8)
        draw_text_centered(fb, "TAP TO CLOSE", 224, WHITE, 1, width=240)

    def _render_pairing_pin(self, fb, pin):
        draw_card(fb, 16, 62, 208, 116, BLACK, AMBER)
        draw_text_centered(fb, "BLE PAIRING PIN", 74, AMBER, 1, width=240)
        draw_text_centered(fb, str(pin), 104, WHITE, 3, width=240)
        draw_text_centered(fb, "Confirm on phone", 154, GRAY, 1, width=240)

    def _render_toast(self, fb, title, body):
        draw_card(fb, 16, 78, 208, 84, BLACK, CYAN)
        draw_text_centered(fb, str(title)[:22], 94, CYAN, 1, width=240)
        draw_text_centered(fb, str(body)[:24], 124, WHITE, 1, width=240)
