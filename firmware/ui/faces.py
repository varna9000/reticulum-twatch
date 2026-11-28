"""Watch faces: Oblivion HUD, Fallout Pip-Boy 3000, Classic, and Settings page.

Strictly follows .agents/rules/screen-layout.md safe-area bands:
- Top corner band    (y = 0..68):   x = 62..348, y >= 22
- Middle band        (y = 70..376): x = 22..388
- Bottom corner band (y = 378..502): x = 56..354, y <= 462 (page dots at y = 476)
"""

import time
from hw.co5300 import (
    BLACK, WHITE, RED, GREEN, BLUE, CYAN, AMBER, GRAY, DGRAY,
    ICE, TEAL, DIM_HUD, OB_AMBER,
    PIP_HI, PIP_BRIGHT, PIP_MID, PIP_DARK, PIP_BG, PIP_WARN, PIP_RAD,
)
from app.state import BRIGHTNESS_NAMES
from .gfx import (
    draw_text,
    draw_text_centered,
    draw_big_clock,
    draw_thin_clock,
    draw_card,
    draw_battery,
    draw_signal_bars,
    draw_page_dots,
    draw_sparkline,
    draw_circle,
    draw_orbital_ticks,
    draw_hud_brackets,
    draw_pip_box,
    draw_pip_bar,
    draw_scanlines,
    draw_pip_tabs,
    draw_qr,
    draw_bolt,
)

_WDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
_MONTHS = ("", "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


class WatchUI:
    def __init__(self, board, state):
        self.board = board
        self.state = state
        self.face = 0  # 0=Clock, 1=Signal, 2=Alerts, 3=Settings
        self.num_faces = 4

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

    def handle_settings_tap(self, x, y):
        if 72 <= y <= 140:
            return "toggle_theme"
        if 150 <= y <= 226:
            return "toggle_haptics" if x < 205 else "toggle_chimes"
        if 236 <= y <= 312:
            return "toggle_wrist" if x < 205 else "cycle_brightness"
        if 322 <= y <= 376:
            return "announce" if x < 205 else "gps_sync"
        return None

    def _dots(self, fb, idx):
        th = self.state.theme
        if th == "fallout":
            draw_page_dots(fb, idx, self.num_faces, cy=476, active_col=PIP_WARN, inactive_col=PIP_DARK)
        elif th == "oblivion":
            draw_page_dots(fb, idx, self.num_faces, cy=476, active_col=ICE, inactive_col=DIM_HUD)
        else:
            draw_page_dots(fb, idx, self.num_faces, cy=476, active_col=CYAN, inactive_col=GRAY)

    def render(self):
        fb = self.board.display.fb
        fb.fill(BLACK)

        # Full-screen Watch ID QR view (when tapped from Clock or Alerts)
        if self.state.show_qr and self.state.watch_qr is not None:
            self._render_qr_screen(fb)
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
        else:
            self._render_settings(fb)

        # Modal overlays (middle band x=26..384, y=120..360)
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

    # =========================================================================
    # FACE 0A: FALLOUT PIP-BOY 3000 WATCH FACE (Phosphor + Vault-Tec Gold)
    # =========================================================================
    def _render_clock_fallout(self, fb):
        st = self.state
        yr, mo, dy, wd, hr, mn, sc = self.board.rtc.datetime()

        # --- Top safe band (y=24..60, x=62..348): Classic Pip-Boy tab rail ---
        draw_pip_tabs(fb, 0, ble_on=st.ble_radio_on)

        # --- Middle band (y=72..374, x=22..388): Hot CRT Clock + Vault-Tec Gauges ---
        draw_big_clock(fb, "%02d:%02d" % (hr, mn), 29, 76, PIP_HI, colon_color=PIP_WARN)
        draw_scanlines(fb, 24, 76, 362, 134, step=5)

        # Retro terminal date + highlighted BLE/RNODE tag (y=218)
        wname = _WDAYS[wd % 7] if 0 <= wd <= 6 else "---"
        mname = _MONTHS[mo] if 1 <= mo <= 12 else "---"
        date_s = "%s %02d %s :%02d" % (wname, dy, mname, sc)
        draw_text(fb, date_s, 30, 218, PIP_MID, 2)
        if st.ble_radio_on:
            draw_text(fb, "[RNODE]", 272, 218, PIP_WARN, 2)
        elif st.ble_connected:
            draw_text(fb, "[BLE]", 296, 218, PIP_BRIGHT, 2)
        else:
            draw_text(fb, "[ADV]", 296, 218, PIP_DARK, 2)

        # Pip-Boy STAT gauges box (y=248..372, x=22..388)
        draw_pip_box(fb, 22, 248, 366, 124, PIP_MID)

        # Row 1: PWR / CHG / USB (Battery HP-style segmented bar)
        plugged = st.charging or st.usb_power
        pwr_lbl = "CHG" if st.charging else ("USB" if st.usb_power else "PWR")
        pwr_col = PIP_WARN if plugged else (PIP_RAD if st.bat_pct < 20 else PIP_BRIGHT)
        draw_text(fb, pwr_lbl, 34, 264, pwr_col, 2)
        draw_pip_bar(fb, 94, 264, 206, 18, st.bat_pct / 100.0, col_on=pwr_col, col_off=PIP_DARK, segs=12)
        draw_text(fb, "%3d%%" % st.bat_pct, 310, 264, PIP_HI if not plugged else PIP_WARN, 2)

        # Row 2: SIG (LoRa RSSI gradient RAD/signal meter)
        draw_text(fb, "SIG", 34, 298, PIP_BRIGHT, 2)
        if st.last_rssi is not None:
            sig_ratio = (st.last_rssi + 125) / 60.0
            sig_txt = "%d" % st.last_rssi
            sig_col = PIP_HI
        else:
            sig_ratio = 0.0
            sig_txt = "IDLE"
            sig_col = PIP_MID
        draw_pip_bar(fb, 94, 298, 206, 18, sig_ratio, col_on=PIP_BRIGHT, col_off=PIP_DARK, segs=12, gradient=True)
        draw_text(fb, sig_txt[:4], 310, 298, sig_col, 2)

        # Row 3: Radio frequency (Vault-Tec gold) + RX/TX counters (phosphor)
        draw_text(fb, "%.1fM SF%d" % (st.freq_khz / 1000.0, st.sf), 34, 336, PIP_WARN, 2)
        draw_text(fb, "RX:%d TX:%d" % (st.rx_count, st.tx_count), 214, 336, PIP_BRIGHT, 2)

        # --- Bottom safe band (y=384..458, x=56..354): Vault-Tec Status Pod ---
        draw_pip_box(fb, 56, 384, 298, 72, PIP_MID)
        hshort = st.watch_hash_hex[:8].upper() if st.watch_hash_hex else "INIT"
        draw_text_centered(fb, "PIP-NODE %s" % hshort, 396, PIP_HI, 2)
        draw_text_centered(fb, "PEERS:%d  NF:%d" % (len(st.heard_peers), st.noise_floor), 426, PIP_MID, 2)

        self._dots(fb, 0)

    # =========================================================================
    # FACE 0B: OBLIVION HUD WATCH FACE
    # =========================================================================
    def _render_clock_oblivion(self, fb):
        st = self.state
        yr, mo, dy, wd, hr, mn, sc = self.board.rtc.datetime()

        # --- Top safe band (y=24..64, x=62..348) ---
        if st.ble_connected:
            ble_col = GREEN if st.ble_radio_on else ICE
            ble_txt = "RNODE" if st.ble_radio_on else "BLE"
        else:
            ble_col = TEAL
            ble_txt = "BLE"
        draw_hud_brackets(fb, 64, 24, 96, 30, ble_col, arm=8)
        draw_text(fb, ble_txt, 72, 31, ble_col, 2)

        plugged = st.charging or st.usb_power
        bat_col = OB_AMBER if plugged else (RED if st.bat_pct < 20 else ICE)
        fb.rect(224, 30, 38, 18, OB_AMBER if plugged else TEAL)
        fb.fill_rect(262, 35, 3, 8, OB_AMBER if plugged else TEAL)
        bw = max(2, int(34 * max(0, min(100, st.bat_pct)) / 100))
        fb.fill_rect(226, 32, bw, 14, bat_col)
        if plugged:
            draw_bolt(fb, 238, 32, BLACK)
        draw_text(fb, "%d%%" % st.bat_pct, 272, 31, OB_AMBER if plugged else ICE, 2)

        fb.hline(64, 62, 282, DIM_HUD)
        fb.hline(165, 62, 80, TEAL)

        # --- Middle band: Orbital HUD dial + sleek thin-stroke clock (y=72..374) ---
        cx, cy = 205, 184
        draw_circle(fb, cx, cy, 110, DIM_HUD)
        draw_circle(fb, cx, cy, 94, DIM_HUD)
        sec_tick = int((sc * 24) // 60)
        draw_orbital_ticks(fb, cx, cy, 98, 108, 24, DIM_HUD, active_idx=sec_tick, active_col=ICE)

        fb.hline(24, cy, 48, TEAL)
        fb.hline(338, cy, 48, TEAL)
        fb.vline(24, cy - 8, 17, ICE)
        fb.vline(385, cy - 8, 17, ICE)

        fb.fill_rect(34, 118, 342, 128, BLACK)
        draw_thin_clock(fb, "%02d:%02d" % (hr, mn), 40, 124, WHITE, ICE)

        wname = _WDAYS[wd % 7] if 0 <= wd <= 6 else "---"
        mname = _MONTHS[mo] if 1 <= mo <= 12 else "---"
        draw_text_centered(fb, "%s %02d %s  :%02d" % (wname, dy, mname, sc), 258, ICE, 2)

        # --- Middle-lower bracketed RF Telemetry Pod (y=298..372, x=24..386) ---
        draw_hud_brackets(fb, 24, 298, 362, 74, TEAL, arm=16)
        freq_s = "%.1fM SF%d" % (st.freq_khz / 1000.0, st.sf)
        draw_text(fb, freq_s, 38, 308, WHITE, 3)
        if st.last_rssi is not None:
            draw_text(fb, "RSSI %d  RX:%d" % (st.last_rssi, st.rx_count), 38, 344, GREEN, 2)
        else:
            draw_text(fb, "NF %d   RX:%d" % (st.noise_floor, st.rx_count), 38, 344, ICE, 2)
        draw_signal_bars(fb, 336, 316, st.last_rssi)

        # --- Bottom safe band (y=384..458, x=56..354) ---
        draw_hud_brackets(fb, 56, 384, 298, 72, DIM_HUD, arm=14)
        hshort = st.watch_hash_hex[:10].upper() if st.watch_hash_hex else "INIT"
        draw_text_centered(fb, "ID %s" % hshort, 394, ICE, 2)
        draw_text_centered(fb, "TX:%d  PEERS:%d" % (st.tx_count, len(st.heard_peers)), 426, TEAL, 2)

        self._dots(fb, 0)

    # =========================================================================
    # FACE 0C: CLASSIC WATCH FACE
    # =========================================================================
    def _render_top_bar_classic(self, fb):
        st = self.state
        if st.ble_connected:
            ble_col = GREEN if st.ble_radio_on else CYAN
            ble_txt = "RNODE" if st.ble_radio_on else "BLE"
        else:
            ble_col = GRAY
            ble_txt = "BLE"
        draw_card(fb, 62, 24, 96, 32, DGRAY, ble_col)
        draw_text(fb, ble_txt, 70, 32, ble_col, 2)
        draw_signal_bars(fb, 174, 28, st.last_rssi)
        draw_battery(fb, 228, 28, st.bat_pct, st.charging, st.usb_power)

    def _render_clock_classic(self, fb):
        st = self.state
        self._render_top_bar_classic(fb)

        yr, mo, dy, wd, hr, mn, sc = self.board.rtc.datetime()
        draw_big_clock(fb, "%02d:%02d" % (hr, mn), 29, 78, WHITE)
        wname = _WDAYS[wd % 7] if 0 <= wd <= 6 else ""
        draw_text_centered(fb, "%s %02d/%02d :%02d" % (wname, dy, mo, sc), 222, CYAN, 3)

        draw_card(fb, 22, 262, 366, 106, DGRAY, BLUE if st.lora_online else RED)
        freq_s = "%.1fM SF%d" % (st.freq_khz / 1000.0, st.sf)
        draw_text(fb, freq_s, 34, 276, WHITE, 3)
        if st.last_rssi is not None:
            draw_text(fb, "%ddBm RX:%d" % (st.last_rssi, st.rx_count), 34, 318, GREEN, 3)
        else:
            draw_text(fb, "NF %d  RX:%d" % (st.noise_floor, st.rx_count), 34, 318, AMBER, 3)

        draw_card(fb, 56, 382, 298, 76, DGRAY, DGRAY)
        hshort = st.watch_hash_hex[:10] if st.watch_hash_hex else "booting"
        draw_text_centered(fb, "ID %s" % hshort, 394, CYAN, 2)
        draw_text_centered(fb, "TX:%d  Peers:%d" % (st.tx_count, len(st.heard_peers)), 426, GRAY, 2)

        self._dots(fb, 0)

    # =========================================================================
    # FACE 1: LORA SIGNAL TELEMETRY
    # =========================================================================
    def _render_signal(self, fb):
        st = self.state
        th = st.theme
        ob = (th == "oblivion")
        fo = (th == "fallout")
        accent = PIP_BRIGHT if fo else (ICE if ob else CYAN)
        sub = PIP_MID if fo else (TEAL if ob else GRAY)
        val_col = PIP_HI if fo else WHITE

        if fo:
            draw_pip_tabs(fb, 1, ble_on=st.ble_radio_on)
        else:
            draw_text_centered(fb, "LORA SIGNAL", 26, accent, 3)
            if ob:
                fb.hline(74, 58, 262, DIM_HUD)

        # Big RSSI / SNR pods (middle band y=70..158, x=22..388)
        if fo:
            draw_pip_box(fb, 22, 70, 178, 88, PIP_MID)
            draw_pip_box(fb, 210, 70, 178, 88, PIP_MID)
        elif ob:
            draw_hud_brackets(fb, 22, 70, 178, 88, GREEN, arm=14)
            draw_hud_brackets(fb, 210, 70, 178, 88, ICE, arm=14)
        else:
            draw_card(fb, 22, 70, 178, 88, DGRAY, GREEN)
            draw_card(fb, 210, 70, 178, 88, DGRAY, CYAN)

        draw_text(fb, "RSSI", 34, 78, sub, 2)
        rssi_txt = ("%d" % st.last_rssi) if st.last_rssi is not None else "--"
        draw_text(fb, rssi_txt, 34, 110, val_col, 4)

        draw_text(fb, "SNR / NF", 222, 78, sub, 2)
        snr_txt = ("%.1f" % st.last_snr) if st.last_snr is not None else ("%d" % st.noise_floor)
        draw_text(fb, snr_txt, 222, 110, val_col, 4)

        draw_text_centered(
            fb,
            "%.2fM SF%d BW%s %ddB" % (st.freq_khz / 1000.0, st.sf, st.bw, st.tx_power),
            168,
            PIP_WARN if fo else (OB_AMBER if ob else AMBER),
            2,
        )

        # Sparkline (y=196..302, x=22..388) — color-coded signal strength even on Fallout!
        draw_sparkline(
            fb, 22, 196, 366, 106, st.rssi_history,
            mono_col=None,
            border_col=PIP_MID if fo else (DIM_HUD if ob else DGRAY),
        )

        # Heard peers (y=314..444, scale=3 names + scale=2 RSSI inside x=58..352)
        draw_text_centered(fb, "PEERS (%d)" % len(st.heard_peers), 314, accent, 3)
        y = 350
        if not st.heard_peers:
            draw_text_centered(fb, "Listening...", y + 14, sub, 3)
        else:
            for p_hash, p_name, p_rssi, p_snr, _ in st.heard_peers[:3]:
                label = (p_name or p_hash)[:9]
                r_s = ("%4d" % p_rssi) if p_rssi is not None else "  --"
                draw_text(fb, label, 60, y, val_col, 3)
                draw_text(fb, r_s, 286, y + 4, PIP_WARN if fo else sub, 2)
                y += 34

        self._dots(fb, 1)

    # =========================================================================
    # FACE 2: DIRECT ALERTS
    # =========================================================================
    def _render_alerts(self, fb):
        st = self.state
        th = st.theme
        ob = (th == "oblivion")
        fo = (th == "fallout")
        accent = PIP_WARN if fo else (OB_AMBER if ob else AMBER)
        sub = PIP_MID if fo else (TEAL if ob else GRAY)
        val_col = PIP_BRIGHT if fo else WHITE

        if fo:
            draw_pip_tabs(fb, 2, ble_on=st.ble_radio_on)
        else:
            draw_text_centered(fb, "ALERTS", 26, accent, 3)
            if ob:
                fb.hline(74, 58, 262, DIM_HUD)

        y = 72
        if not st.alerts:
            if st.watch_qr is not None:
                # Show scannable Watch ID QR directly inside middle safe band (y=78..353)
                draw_qr(fb, st.watch_qr, cx=205, cy=216, scale=5, quiet=14)
            else:
                if fo:
                    draw_pip_box(fb, 26, 128, 358, 130, PIP_MID)
                elif ob:
                    draw_hud_brackets(fb, 26, 128, 358, 130, TEAL, arm=16)
                else:
                    draw_card(fb, 26, 128, 358, 130, DGRAY, GRAY)
                draw_text_centered(fb, "No alerts", 158, val_col if fo else (ICE if ob else GRAY), 3)
                draw_text_centered(fb, "Scan watch QR", 204, sub, 3)
        else:
            for a in st.alerts[:3]:
                col = accent if a["unread"] else (PIP_MID if fo else (TEAL if ob else BLUE))
                if fo:
                    draw_pip_box(fb, 22, y, 366, 96, col)
                elif ob:
                    draw_hud_brackets(fb, 22, y, 366, 96, col, arm=14)
                else:
                    draw_card(fb, 22, y, 366, 96, DGRAY, col)
                hdr = (a["title"] or a["sender"])[:14]
                body = (a["body"] or "")[:14]
                draw_text(fb, hdr, 34, y + 12, accent, 3)
                draw_text(fb, body, 34, y + 50, val_col, 3)
                y += 104

        h = st.watch_hash_hex
        if h:
            draw_text_centered(fb, "ID " + h[:12], 392, PIP_BRIGHT if fo else (ICE if ob else CYAN), 2)
            draw_text_centered(fb, "Tap ID for QR" if st.alerts else "Scan in phone app", 422, sub, 2)

        self._dots(fb, 2)

    def _render_qr_screen(self, fb):
        st = self.state
        th = st.theme
        accent = PIP_BRIGHT if th == "fallout" else (ICE if th == "oblivion" else CYAN)
        sub = PIP_MID if th == "fallout" else (TEAL if th == "oblivion" else GRAY)
        draw_text_centered(fb, "WATCH ID QR", 26, accent, 3)
        draw_qr(fb, st.watch_qr, cx=205, cy=218, scale=5, quiet=14)
        if st.watch_hash_hex:
            draw_text_centered(fb, st.watch_hash_hex[:16], 386, accent, 2)
        draw_text_centered(fb, "Tap to close", 422, sub, 2)

    # =========================================================================
    # FACE 3: SETTINGS (STYLE, HAPTICS, CHIMES, WRIST WAKE, BRIGHTNESS, ANNOUNCE)
    # =========================================================================
    def _draw_setting_box(self, fb, x, y, w, h, active, fo, ob, col_on, col_off):
        col = col_on if active else col_off
        if fo:
            draw_pip_box(fb, x, y, w, h, col)
        elif ob:
            draw_hud_brackets(fb, x, y, w, h, col, arm=12)
        else:
            draw_card(fb, x, y, w, h, DGRAY, col)

    def _render_settings(self, fb):
        st = self.state
        th = st.theme
        ob = (th == "oblivion")
        fo = (th == "fallout")
        accent = PIP_BRIGHT if fo else (ICE if ob else CYAN)
        sub = PIP_MID if fo else (TEAL if ob else GRAY)
        val_col = PIP_HI if fo else WHITE
        warn_col = PIP_WARN if fo else (OB_AMBER if ob else AMBER)
        off_col = PIP_DARK if fo else (DIM_HUD if ob else GRAY)

        if fo:
            draw_pip_tabs(fb, 3, ble_on=st.ble_radio_on)
        else:
            draw_text_centered(fb, "SETTINGS", 26, accent, 3)
            if ob:
                fb.hline(74, 58, 262, DIM_HUD)

        # Row 1: Face Style (y=72..140, x=22..388)
        self._draw_setting_box(fb, 22, 72, 366, 68, True, fo, ob, PIP_WARN if fo else accent, off_col)
        draw_text(fb, "STYLE", 36, 82, sub, 2)
        draw_text(fb, st.theme.upper(), 140, 94, PIP_WARN if fo else val_col, 3)

        # Row 2: Haptics (left) & Chimes (right) (y=150..226)
        self._draw_setting_box(fb, 22, 150, 176, 76, st.haptics_on, fo, ob, accent, off_col)
        draw_text(fb, "HAPTIC", 36, 160, sub, 2)
        draw_text(fb, "ON" if st.haptics_on else "OFF", 36, 188, val_col if st.haptics_on else sub, 3)

        self._draw_setting_box(fb, 212, 150, 176, 76, st.chimes_on, fo, ob, accent, off_col)
        draw_text(fb, "CHIMES", 226, 160, sub, 2)
        draw_text(fb, "ON" if st.chimes_on else "OFF", 226, 188, val_col if st.chimes_on else sub, 3)

        # Row 3: Wrist Wake (left) & Brightness (right) (y=236..312)
        self._draw_setting_box(fb, 22, 236, 176, 76, st.wrist_wake_on, fo, ob, accent, off_col)
        draw_text(fb, "WRIST", 36, 246, sub, 2)
        draw_text(fb, "ON" if st.wrist_wake_on else "OFF", 36, 274, val_col if st.wrist_wake_on else sub, 3)

        self._draw_setting_box(fb, 212, 236, 176, 76, True, fo, ob, sub, off_col)
        draw_text(fb, "BRIGHT", 226, 246, sub, 2)
        bname = BRIGHTNESS_NAMES[st.brightness_idx % len(BRIGHTNESS_NAMES)]
        draw_text(fb, bname, 226, 274, val_col, 3)

        # Row 4: Manual LoRa Announce (left) & One-Shot GPS Sync (right) (y=322..374)
        self._draw_setting_box(fb, 22, 322, 176, 52, True, fo, ob, warn_col, off_col)
        draw_text(fb, "ANNOUNCE", 44, 340, warn_col, 2)

        gps_col = warn_col if st.gnss_active else (GREEN if st.gnss_synced else accent)
        self._draw_setting_box(fb, 212, 322, 176, 52, True, fo, ob, gps_col, off_col)
        if st.gnss_active:
            draw_text(fb, "GPS %2dSAT" % st.gnss_sats, 224, 340, warn_col, 2)
        elif st.gnss_synced:
            draw_text(fb, "GPS OK", 252, 340, GREEN, 2)
        else:
            draw_text(fb, "GPS SYNC", 236, 340, accent, 2)

        # Footer hint strictly inside bottom safe band (y=396..452, x=56..354)
        draw_text_centered(fb, "Tap tile to toggle", 398, sub, 2)
        draw_text_centered(fb, "U/D swipe = style", 426, sub, 2)

        self._dots(fb, 3)

    # =========================================================================
    # MODAL OVERLAYS (middle band x=26..384, y=120..360)
    # =========================================================================
    def _render_pairing_pin(self, fb, pin):
        fo = (self.state.theme == "fallout")
        c1 = PIP_BRIGHT if fo else ICE
        c2 = PIP_MID if fo else TEAL
        draw_card(fb, 30, 130, 350, 220, BLACK, c1)
        if fo:
            draw_pip_box(fb, 34, 134, 342, 212, c1)
        else:
            draw_hud_brackets(fb, 34, 134, 342, 212, c1, arm=20)
        draw_text_centered(fb, "BLE PIN", 156, c1, 3)
        pin_s = "%06d" % int(pin)
        draw_text_centered(fb, pin_s[:3] + " " + pin_s[3:], 216, c1 if fo else WHITE, 4)
        draw_text_centered(fb, "Enter on phone", 292, c2, 2)

    def _render_toast(self, fb, title, body):
        fo = (self.state.theme == "fallout")
        c1 = PIP_WARN if fo else OB_AMBER
        draw_card(fb, 26, 136, 358, 190, BLACK, c1)
        if fo:
            draw_pip_box(fb, 30, 140, 350, 182, c1)
        else:
            draw_hud_brackets(fb, 30, 140, 350, 182, c1, arm=18)
        draw_text_centered(fb, (title or "ALERT")[:13], 160, c1, 3)
        draw_text_centered(fb, (body or "")[:13], 216, PIP_BRIGHT if fo else WHITE, 3)
        if len(body or "") > 13:
            draw_text_centered(fb, body[13:26], 260, PIP_BRIGHT if fo else WHITE, 3)
