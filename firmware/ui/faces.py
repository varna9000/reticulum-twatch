"""Watch faces: Oblivion HUD, Fallout Pip-Boy 3000, Classic, and Settings page.

Strictly follows .agents/rules/screen-layout.md safe-area bands:
- Top corner band    (y = 0..68):   x = 62..348, y >= 22
- Middle band        (y = 70..376): x = 22..388
- Bottom corner band (y = 378..502): x = 56..354, y <= 462 (page dots at y = 476)
"""

import time
from ui.colors import (
    BLACK, WHITE, RED, GREEN, BLUE, CYAN, AMBER, GRAY, DGRAY,
    ICE, TEAL, DIM_HUD, OB_AMBER,
    PIP_HI, PIP_BRIGHT, PIP_MID, PIP_DARK, PIP_BG, PIP_WARN, PIP_RAD,
    CL_WHITE, CL_SILVER, CL_SLATE, CL_HAIR, CL_CYAN, CL_GREEN, CL_GOLD, CL_RED,
)
from app.state import BRIGHTNESS_NAMES
from .gfx import (
    draw_text,
    draw_text_centered,
    wrap_text,
    draw_big_clock,
    draw_thin_clock,
    draw_classic_clock,
    draw_oct_dot,
    draw_card,
    draw_battery,
    draw_battery_slim,
    draw_signal_bars,
    draw_page_dots,
    draw_page_dots_capsule,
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
    draw_bt_icon,
)

_WDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
_MONTHS = ("", "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


class WatchUI:
    def __init__(self, board, state):
        self.board = board
        self.state = state
        self.face = 0  # 0=Clock, 1=Signal, 2=Alerts, 3=Display/Audio CFG, 4=Power/Radio PWR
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

    ALERT_LINE_CHARS = 14
    ALERT_VISIBLE_LINES = 11
    ALERT_SCROLL_STEP = 5

    def handle_alerts_tap(self, x, y):
        if self.face != 2 or not self.state.alerts:
            return None
        if 22 <= x <= 388:
            for i in range(min(3, len(self.state.alerts))):
                top = 72 + i * 104
                if top <= y <= top + 96:
                    return i
        return None

    def is_alert_close_tap(self, x, y):
        return y >= 418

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
            if 78 <= y <= 176:
                return "toggle_theme"
            if 190 <= y <= 288:
                return "toggle_haptics" if x < 205 else "toggle_chimes"
            if 302 <= y <= 374:
                return "cycle_brightness"
        elif self.face == 4:
            if 78 <= y <= 176:
                return "toggle_ble" if x < 205 else "toggle_wrist"
            if 190 <= y <= 288:
                return "announce"
            if 302 <= y <= 374:
                return "gps_sync"
        return None

    def _dots(self, fb, idx):
        th = self.state.theme
        if th == "fallout":
            draw_page_dots_capsule(fb, idx, self.num_faces, cy=476, active_col=PIP_WARN, inactive_col=PIP_DARK)
        elif th == "oblivion":
            draw_page_dots_capsule(fb, idx, self.num_faces, cy=476, active_col=ICE, inactive_col=DIM_HUD)
        else:
            draw_page_dots_capsule(fb, idx, self.num_faces, cy=476, active_col=CL_CYAN, inactive_col=CL_SLATE)

    def render(self):
        fb = self.board.display.fb
        fb.fill(BLACK)

        # Full-screen Watch ID QR view or full-screen message viewer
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
    # FACE 0A: FALLOUT PIP-BOY 3000 WATCH FACE (Decluttered Phosphor + Gold)
    # =========================================================================
    def _render_clock_fallout(self, fb):
        st = self.state
        yr, mo, dy, wd, hr, mn, sc = self.board.rtc.datetime()

        # Top safe band (x=62..348, y=26..58): Iconic 5-tab Pip-Boy notch bar
        draw_pip_tabs(fb, 0, ble_on=st.ble_radio_on)

        # Clean single-row date + universal Bluetooth rune icon (y=96)
        wname = _WDAYS[wd % 7] if 0 <= wd <= 6 else "---"
        mname = _MONTHS[mo] if 1 <= mo <= 12 else "---"
        draw_text(fb, "%s %02d %s" % (wname, dy, mname), 36, 96, PIP_MID, 2)

        if not st.ble_on:
            draw_bt_icon(fb, 358, 95, PIP_DARK, slashed=True, slash_col=PIP_MID)
        elif st.ble_connected and st.ble_radio_on:
            draw_bt_icon(fb, 274, 95, PIP_BRIGHT)
            draw_text(fb, "RNODE", 292, 96, PIP_WARN, 2)
        elif st.ble_connected:
            draw_bt_icon(fb, 358, 95, PIP_BRIGHT)
        else:
            draw_bt_icon(fb, 358, 95, PIP_MID)

        # Commanding Phosphor Hero Clock (y=138..268) with subtle digit-only CRT scanlines
        colon_col = PIP_WARN if (sc % 2) == 0 else PIP_MID
        draw_big_clock(fb, "%02d:%02d" % (hr, mn), 29, 138, PIP_HI, colon_color=colon_col)
        draw_scanlines(fb, 26, 138, 358, 132, step=7)

        # Crisp 12-segment Pip-Boy seconds AP bar + :SS (y=296..314, x=48..362)
        draw_pip_bar(fb, 48, 300, 250, 10, sc / 59.0, col_on=PIP_BRIGHT, col_off=PIP_DARK, segs=12)
        draw_text(fb, ":%02d" % sc, 312, 296, PIP_MID, 2)

        # Single open-rail Pip-Boy bottom strip (y=378..448, strictly x=56..354)
        fb.hline(56, 378, 298, PIP_MID)
        fb.hline(56, 379, 298, PIP_MID)
        fb.vline(56, 378, 9, PIP_MID)
        fb.vline(57, 378, 9, PIP_MID)
        fb.vline(352, 378, 9, PIP_MID)
        fb.vline(353, 378, 9, PIP_MID)

        # Row 1 (y=394): PWR/CHG compact 8-seg HP bar + %
        plugged = st.charging or st.usb_power
        pwr_lbl = "CHG" if st.charging else ("USB" if st.usb_power else "PWR")
        pwr_col = PIP_WARN if plugged else (PIP_RAD if st.bat_pct < 20 else PIP_BRIGHT)
        draw_text(fb, pwr_lbl, 66, 394, pwr_col, 2)
        draw_pip_bar(fb, 124, 396, 146, 12, st.bat_pct / 100.0, col_on=pwr_col, col_off=PIP_DARK, segs=8)
        draw_text(fb, "%3d%%" % st.bat_pct, 280, 394, PIP_WARN if plugged else PIP_HI, 2)

        # Row 2 (y=428): Centered compact RF strip inside x=56..354
        freq_s = "%.1fMHz" % (st.freq_khz / 1000.0)
        rssi_s = ("%ddB" % st.last_rssi) if st.last_rssi is not None else "IDLE"
        rf_w = (len(freq_s) + len(rssi_s)) * 16 + 16
        rf_x = max(56, (410 - rf_w) // 2)
        draw_text(fb, freq_s, rf_x, 428, PIP_WARN, 2)
        draw_text(fb, rssi_s, rf_x + len(freq_s) * 16 + 16, 428, PIP_BRIGHT if st.last_rssi is not None else PIP_MID, 2)

        self._dots(fb, 0)

    # =========================================================================
    # FACE 0B: OBLIVION DRONE HUD WATCH FACE (Decluttered Optical Reticle)
    # =========================================================================
    def _render_clock_oblivion(self, fb):
        st = self.state
        yr, mo, dy, wd, hr, mn, sc = self.board.rtc.datetime()

        # Top safe band (x=62..348, y=26..56): Bluetooth rune icon + slim battery
        if not st.ble_on:
            draw_bt_icon(fb, 68, 31, DIM_HUD, slashed=True, slash_col=TEAL)
        elif st.ble_connected and st.ble_radio_on:
            draw_bt_icon(fb, 68, 31, GREEN)
            draw_text(fb, "RNODE", 86, 32, GREEN, 2)
        elif st.ble_connected:
            draw_bt_icon(fb, 68, 31, ICE)
        else:
            draw_bt_icon(fb, 68, 31, TEAL)
        draw_battery_slim(fb, 238, 29, st.bat_pct, st.charging, st.usb_power,
                          frame_col=TEAL, fill_norm=ICE, text_col=ICE, chg_col=OB_AMBER)

        # Center Hero Zone: Floating 24-tick orbital dial around sleek thin clock
        cx, cy = 205, 218
        sec_tick = int((sc * 24) // 60)
        draw_orbital_ticks(fb, cx, cy, 124, 134, 24, DIM_HUD, active_idx=sec_tick, active_col=ICE)

        # Minimal horizontal optical crosshair ticks at left/right edges
        fb.hline(24, cy, 10, TEAL)
        fb.hline(376, cy, 10, TEAL)
        fb.vline(24, cy - 6, 13, ICE)
        fb.vline(385, cy - 6, 13, ICE)

        # Pure-black horizontal corridor for hero digits
        fb.fill_rect(36, 152, 338, 132, BLACK)

        # Date floating inside upper optical arc (y=114)
        wname = _WDAYS[wd % 7] if 0 <= wd <= 6 else "---"
        mname = _MONTHS[mo] if 1 <= mo <= 12 else "---"
        rest_d = "%02d %s" % (dy, mname)
        date_x = (410 - (len(wname) + 1 + len(rest_d)) * 16) // 2
        draw_text(fb, wname, date_x, 114, TEAL, 2)
        draw_text(fb, rest_d, date_x + (len(wname) + 1) * 16, 114, ICE, 2)

        # Sleek Oblivion thin-stroke geometric clock (y=160..276)
        draw_thin_clock(fb, "%02d:%02d" % (hr, mn), 40, 160, WHITE, ICE if (sc % 2) == 0 else TEAL)

        # Optical seconds readout inside lower arc (y=302)
        fb.hline(146, 310, 22, DIM_HUD)
        draw_text_centered(fb, ":%02d" % sc, 302, ICE, 2)
        fb.hline(242, 310, 22, DIM_HUD)

        # Bottom minimal optical RF strip (y=384..446, strictly x=56..354)
        fb.hline(56, 384, 12, DIM_HUD)
        fb.vline(56, 384, 10, DIM_HUD)
        fb.hline(342, 384, 12, DIM_HUD)
        fb.vline(353, 384, 10, DIM_HUD)

        freq_s = "%.1fMHz" % (st.freq_khz / 1000.0)
        rssi_s = ("%ddB" % st.last_rssi) if st.last_rssi is not None else "IDLE"
        if st.last_rssi is None:
            rssi_col = TEAL
        elif st.last_rssi >= -90:
            rssi_col = GREEN
        elif st.last_rssi >= -105:
            rssi_col = ICE
        else:
            rssi_col = OB_AMBER
        row1_w = 33 + 10 + len(freq_s) * 16 + 12 + len(rssi_s) * 16
        row1_x = max(56, (410 - row1_w) // 2)
        draw_signal_bars(fb, row1_x, 394, st.last_rssi, off_col=DIM_HUD, green_col=GREEN, amber_col=OB_AMBER, red_col=RED)
        draw_text(fb, freq_s, row1_x + 43, 398, WHITE, 2)
        draw_text(fb, rssi_s, row1_x + 43 + len(freq_s) * 16 + 12, 398, rssi_col, 2)

        sub_s = ("RX %d  TX %d" % (st.rx_count, st.tx_count)) if st.last_rssi is not None else ("NF %d  RX %d" % (st.noise_floor, st.rx_count))
        draw_text_centered(fb, sub_s, 428, TEAL, 2)

        self._dots(fb, 0)

    # =========================================================================
    # FACE 0C: CLASSIC WATCH FACE (Minimalist Horological)
    # =========================================================================
    def _render_clock_classic(self, fb):
        st = self.state
        yr, mo, dy, wd, hr, mn, sc = self.board.rtc.datetime()

        # Top safe band (x=62..348, y=26..56): Bluetooth rune icon + slim battery
        if not st.ble_on:
            draw_bt_icon(fb, 68, 31, CL_HAIR, slashed=True, slash_col=CL_SLATE)
        elif st.ble_connected and st.ble_radio_on:
            draw_bt_icon(fb, 68, 31, CL_GREEN)
            draw_text(fb, "RNODE", 86, 32, CL_GREEN, 2)
        elif st.ble_connected:
            draw_bt_icon(fb, 68, 31, CL_CYAN)
        else:
            draw_bt_icon(fb, 68, 31, CL_SLATE)
        draw_battery_slim(fb, 238, 29, st.bat_pct, st.charging, st.usb_power,
                          frame_col=CL_SLATE, fill_norm=CL_GREEN, text_col=CL_SILVER, chg_col=CL_GOLD)

        # Larger centered date above hero clock (scale=3, y=104..128)
        wname = _WDAYS[wd % 7] if 0 <= wd <= 6 else "---"
        mname = _MONTHS[mo] if 1 <= mo <= 12 else "---"
        rest_d = "%02d %s" % (dy, mname)
        date_x = (410 - (len(wname) + 1 + len(rest_d)) * 24) // 2
        draw_text(fb, wname, date_x, 104, CL_CYAN, 3)
        draw_text(fb, rest_d, date_x + (len(wname) + 1) * 24, 104, CL_SILVER, 3)

        # Commanding 72x132 chamfered platinum hero clock (y=152..284)
        draw_classic_clock(fb, "%02d:%02d" % (hr, mn), 28, 152, CL_WHITE, CL_CYAN, (sc % 2) == 0)

        # Whisper-thin 60s chronometer bar + :SS (y=306..324, x=56..354)
        tx, ty, tw = 56, 314, 238
        fb.hline(tx, ty, tw, CL_HAIR)
        for i in range(5):
            fb.vline(tx + (i * tw) // 4, ty - 3, 7, CL_SLATE)
        prog_w = int((sc * tw) // 59)
        if prog_w > 0:
            fb.fill_rect(tx, ty - 1, prog_w, 3, CL_CYAN)
        pip_x = max(tx, min(tx + tw - 3, tx + prog_w - 1))
        fb.fill_rect(pip_x, ty - 3, 3, 7, CL_WHITE)
        draw_text(fb, ":", 306, 306, CL_SLATE, 2)
        draw_text(fb, "%02d" % sc, 322, 306, CL_SILVER, 2)

        # Bottom LoRa strip with larger scale=3 numbers + baseline-aligned scale=2 units
        fb.hline(95, 352, 220, CL_HAIR)
        freq_num = "%.1f" % (st.freq_khz / 1000.0)
        freq_unit = "MHz"
        freq_w = len(freq_num) * 24 + len(freq_unit) * 16
        if st.last_rssi is not None:
            rssi_num = "%d" % st.last_rssi
            rssi_unit = "dB"
            rssi_w = len(rssi_num) * 24 + len(rssi_unit) * 16
        else:
            rssi_num = "IDLE"
            rssi_unit = ""
            rssi_w = len(rssi_num) * 24
        if st.last_rssi is None:
            rssi_col = CL_SLATE
        elif st.last_rssi >= -90:
            rssi_col = CL_GREEN
        elif st.last_rssi >= -105:
            rssi_col = CL_CYAN
        elif st.last_rssi >= -116:
            rssi_col = CL_GOLD
        else:
            rssi_col = CL_RED
        row1_gap = 18
        row1_w = 33 + 10 + freq_w + row1_gap + rssi_w
        row1_x = max(24, (410 - row1_w) // 2)
        draw_signal_bars(fb, row1_x, 367, st.last_rssi, off_col=CL_HAIR, green_col=CL_GREEN, amber_col=CL_GOLD, red_col=CL_RED)
        fx = row1_x + 43
        draw_text(fb, freq_num, fx, 368, CL_WHITE, 3)
        draw_text(fb, freq_unit, fx + len(freq_num) * 24, 375, CL_SILVER, 2)
        rx = fx + freq_w + row1_gap
        draw_text(fb, rssi_num, rx, 368, rssi_col, 3)
        if rssi_unit:
            draw_text(fb, rssi_unit, rx + len(rssi_num) * 24, 375, rssi_col, 2)

        sub_s = ("RX %d TX %d" % (st.rx_count, st.tx_count)) if st.last_rssi is not None else ("NF%d RX %d" % (st.noise_floor, st.rx_count))
        sub_scale = 3 if len(sub_s) <= 12 else 2
        draw_text_centered(fb, sub_s, 416 if sub_scale == 3 else 420, CL_SLATE, sub_scale)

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
                raw_body = (a["body"] or "").replace("\r", " ").replace("\n", " ")
                body = (raw_body[:12] + "..") if len(raw_body) > 14 else raw_body
                draw_text(fb, hdr, 34, y + 12, accent, 3)
                draw_text(fb, body, 34, y + 50, val_col, 3)
                y += 104

        h = st.watch_hash_hex
        if h:
            draw_text_centered(fb, "ID " + h[:12], 392, PIP_BRIGHT if fo else (ICE if ob else CYAN), 2)
            draw_text_centered(fb, "Tap msg or ID->QR" if st.alerts else "Scan in phone app", 422, sub, 2)

        self._dots(fb, 2)

    def _render_alert_detail(self, fb, alert):
        st = self.state
        th = st.theme
        ob = (th == "oblivion")
        fo = (th == "fallout")
        accent = PIP_WARN if fo else (OB_AMBER if ob else AMBER)
        sub = PIP_MID if fo else (TEAL if ob else GRAY)
        val_col = PIP_HI if fo else WHITE
        border_col = PIP_MID if fo else (TEAL if ob else BLUE)
        track_col = PIP_DARK if fo else (DIM_HUD if ob else DGRAY)

        lines = self.alert_wrapped_lines(alert)
        total = len(lines)
        vis = self.ALERT_VISIBLE_LINES
        max_scroll = max(0, total - vis)
        scroll = max(0, min(max_scroll, st.alert_scroll))
        st.alert_scroll = scroll

        # Top safe band (x=62..348, y=22..68): clean frameless header + scroll indicator
        hdr = (alert.get("title") or alert.get("sender") or "MESSAGE")[:11]
        if total > vis:
            draw_text_centered(fb, hdr, 22, accent, 3)
            end_ln = min(total, scroll + vis)
            up_m = "^ " if scroll > 0 else "  "
            dn_m = " v" if scroll < max_scroll else "  "
            meta = "%s%d-%d/%d%s" % (up_m, scroll + 1, end_ln, total, dn_m)
            draw_text_centered(fb, meta, 50, sub, 2)
        else:
            draw_text_centered(fb, hdr, 30, accent, 3)
        fb.hline(66, 68, 278, track_col)

        # Middle body area (x=22..388, y=76..400): frameless large scale=3 body text (11 lines)
        y = 76
        for line in lines[scroll:scroll + vis]:
            if line:
                draw_text(fb, line, 26, y, val_col, 3)
            y += 30

        # Thin scrollbar on right edge only when scrollable
        if total > vis:
            track_x, track_y, track_w, track_h = 380, 78, 4, 324
            fb.fill_rect(track_x, track_y, track_w, track_h, track_col)
            thumb_h = max(24, (track_h * vis) // total)
            thumb_y = track_y + ((track_h - thumb_h) * scroll) // max_scroll
            fb.fill_rect(track_x, thumb_y, track_w, thumb_h, accent)

        # Bottom CLOSE button centered between corner arcs (x=104..306, y=430..482)
        fb.hline(66, 418, 278, track_col)
        fb.rect(104, 430, 202, 52, border_col)
        draw_text_centered(fb, "CLOSE", 444, accent, 3)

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
    # FACE 3: CFG — DISPLAY & FEEDBACK (STYLE, HAPTICS, CHIMES, BRIGHTNESS)
    # =========================================================================
    def _draw_setting_box(self, fb, x, y, w, h, active, fo, ob, col_on, col_off):
        col = col_on if active else col_off
        if fo:
            draw_pip_box(fb, x, y, w, h, col)
        elif ob:
            draw_hud_brackets(fb, x, y, w, h, col, arm=12)
        else:
            draw_card(fb, x, y, w, h, DGRAY, col)

    def _render_settings_ui(self, fb):
        st = self.state
        th = st.theme
        ob = (th == "oblivion")
        fo = (th == "fallout")
        accent = PIP_BRIGHT if fo else (ICE if ob else CYAN)
        sub = PIP_MID if fo else (TEAL if ob else GRAY)
        val_col = PIP_HI if fo else WHITE
        off_col = PIP_DARK if fo else (DIM_HUD if ob else GRAY)

        if fo:
            draw_pip_tabs(fb, 3, ble_on=st.ble_radio_on)
        else:
            draw_text_centered(fb, "DISPLAY", 26, accent, 3)
            if ob:
                fb.hline(74, 58, 262, DIM_HUD)

        # Row 1: Face Style (y=78..176, full middle safe span x=22..388)
        self._draw_setting_box(fb, 22, 78, 366, 98, True, fo, ob, PIP_WARN if fo else accent, off_col)
        draw_text(fb, "STYLE", 38, 92, sub, 2)
        draw_text(fb, st.theme.upper(), 38, 126, PIP_WARN if fo else val_col, 3)

        # Row 2: Haptics (left) & Chimes (right) (y=190..288)
        self._draw_setting_box(fb, 22, 190, 176, 98, st.haptics_on, fo, ob, accent, off_col)
        draw_text(fb, "HAPTIC", 38, 204, sub, 2)
        draw_text(fb, "ON" if st.haptics_on else "OFF", 38, 238, val_col if st.haptics_on else sub, 3)

        self._draw_setting_box(fb, 212, 190, 176, 98, st.chimes_on, fo, ob, accent, off_col)
        draw_text(fb, "CHIMES", 228, 204, sub, 2)
        draw_text(fb, "ON" if st.chimes_on else "OFF", 228, 238, val_col if st.chimes_on else sub, 3)

        # Row 3: Brightness (y=302..374)
        self._draw_setting_box(fb, 22, 302, 366, 72, True, fo, ob, sub, off_col)
        draw_text(fb, "BRIGHT", 38, 328, sub, 2)
        bname = BRIGHTNESS_NAMES[st.brightness_idx % len(BRIGHTNESS_NAMES)]
        draw_text(fb, bname, 190, 324, val_col, 3)

        # Footer strictly inside bottom safe band (y=396..452, x=56..354)
        draw_text_centered(fb, "Tap tile to toggle", 398, sub, 2)
        draw_text_centered(fb, "Next -> Power & RF", 426, sub, 2)

        self._dots(fb, 3)

    # =========================================================================
    # FACE 4: PWR — POWER, RADIO & SYNC (BLE, WRIST WAKE, ANNOUNCE, GPS SYNC)
    # =========================================================================
    def _render_settings_pwr(self, fb):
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
            draw_pip_tabs(fb, 4, ble_on=st.ble_radio_on)
        else:
            draw_text_centered(fb, "POWER & RF", 26, accent, 3)
            if ob:
                fb.hline(74, 58, 262, DIM_HUD)

        # Row 1: BLE Radio (left) & Wrist Wake (right) (y=78..176)
        self._draw_setting_box(fb, 22, 78, 176, 98, st.ble_on, fo, ob, accent, off_col)
        draw_text(fb, "BLE", 38, 92, sub, 2)
        draw_text(fb, "ON" if st.ble_on else "OFF", 38, 126, val_col if st.ble_on else sub, 3)

        self._draw_setting_box(fb, 212, 78, 176, 98, st.wrist_wake_on, fo, ob, accent, off_col)
        draw_text(fb, "WRIST", 228, 92, sub, 2)
        draw_text(fb, "ON" if st.wrist_wake_on else "OFF", 228, 126, val_col if st.wrist_wake_on else sub, 3)

        # Row 2: Manual LoRa Announce (y=190..288)
        self._draw_setting_box(fb, 22, 190, 366, 98, True, fo, ob, warn_col, off_col)
        draw_text(fb, "LORA MESH", 38, 204, sub, 2)
        draw_text(fb, "SEND ANNOUNCE", 38, 238, warn_col, 3)

        # Row 3: One-Shot GPS Time Sync (y=302..374)
        gps_col = warn_col if st.gnss_active else (GREEN if st.gnss_synced else accent)
        self._draw_setting_box(fb, 22, 302, 366, 72, True, fo, ob, gps_col, off_col)
        if st.gnss_active:
            draw_text_centered(fb, "GPS %2d SAT" % st.gnss_sats, 326, warn_col, 3)
        elif st.gnss_synced:
            draw_text_centered(fb, "GPS SYNC OK", 326, GREEN, 3)
        else:
            draw_text_centered(fb, "GPS TIME SYNC", 326, accent, 3)

        # Footer strictly inside bottom safe band (y=396..452, x=56..354)
        if not st.ble_on:
            draw_text_centered(fb, "BLE OFF = DEEP SLEEP", 398, warn_col, 2)
            draw_text_centered(fb, "LoRa RX stays live", 426, sub, 2)
        else:
            draw_text_centered(fb, "BLE ON = RNODE MODE", 398, sub, 2)
            draw_text_centered(fb, "Turn OFF for max bat", 426, sub, 2)

        self._dots(fb, 4)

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
