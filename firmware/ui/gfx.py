"""Lightweight graphics & scaled typography helpers for T-Watch displays."""

import math
import framebuf
from ui.colors import (
    BLACK, WHITE, RED, GREEN, BLUE, CYAN, AMBER, GRAY, DGRAY,
    ICE, TEAL, DIM_HUD, OB_AMBER,
    PIP_HI, PIP_BRIGHT, PIP_MID, PIP_DARK, PIP_BG, PIP_WARN, PIP_RAD,
)

# Reusable 8x8 scratch buffer for scaled bitmap text rendering
_CHAR_BUF = bytearray(8 * 8 * 2)
_CHAR_FB = framebuf.FrameBuffer(_CHAR_BUF, 8, 8, framebuf.RGB565)

# 7-segment bitmask for crisp giant clock digits:
# bits: 0=top, 1=top-right, 2=bot-right, 3=bottom, 4=bot-left, 5=top-left, 6=middle
_SEG_MAP = {
    "0": 0x3F, "1": 0x06, "2": 0x5B, "3": 0x4F, "4": 0x66,
    "5": 0x6D, "6": 0x7D, "7": 0x07, "8": 0x7F, "9": 0x6F,
    "-": 0x40, " ": 0x00,
}


def draw_text(fb, text, x, y, color, scale=2):
    """Render ASCII text scaled by integer factor (1, 2, 3, ...)."""
    if scale <= 1:
        fb.text(text, x, y, color)
        return
    step = 8 * scale
    cx = x
    for ch in text:
        if ch == " ":
            cx += step
            continue
        _CHAR_FB.fill(0)
        _CHAR_FB.text(ch, 0, 0, 0xFFFF)
        for py in range(8):
            ry = y + py * scale
            for px in range(8):
                if _CHAR_FB.pixel(px, py):
                    fb.fill_rect(cx + px * scale, ry, scale, scale, color)
        cx += step


def draw_text_centered(fb, text, cy, color, scale=2, width=410):
    tw = len(text) * 8 * scale
    draw_text(fb, text, max(0, (width - tw) // 2), cy, color, scale)


def draw_big_digit(fb, ch, x, y, w, h, t, color):
    """Draw a clean rounded-look 7-segment digit at (x, y) of size (w, h), thickness t."""
    if ch == ":":
        r = max(4, t // 2 + 2)
        fb.fill_rect(x + w // 2 - r // 2, y + h // 3 - r // 2, r, r, color)
        fb.fill_rect(x + w // 2 - r // 2, y + (2 * h) // 3 - r // 2, r, r, color)
        return
    mask = _SEG_MAP.get(ch, 0)
    if not mask:
        return
    half = h // 2
    g = 3  # corner gap
    if mask & 0x01:  # top
        fb.fill_rect(x + g, y, w - 2 * g, t, color)
    if mask & 0x02:  # top-right
        fb.fill_rect(x + w - t, y + g, t, half - g - 1, color)
    if mask & 0x04:  # bot-right
        fb.fill_rect(x + w - t, y + half + 1, t, half - g - 1, color)
    if mask & 0x08:  # bottom
        fb.fill_rect(x + g, y + h - t, w - 2 * g, t, color)
    if mask & 0x10:  # bot-left
        fb.fill_rect(x, y + half + 1, t, half - g - 1, color)
    if mask & 0x20:  # top-left
        fb.fill_rect(x, y + g, t, half - g - 1, color)
    if mask & 0x40:  # middle
        fb.fill_rect(x + g, y + half - t // 2, w - 2 * g, t, color)


def draw_big_clock(fb, hhmm, x, y, color=WHITE, colon_color=None):
    """Draw 'HH:MM' in giant crisp 7-segment digits (total width ~352px, height 130px)."""
    w, h, t = 70, 130, 14
    cx = x
    cc = color if colon_color is None else colon_color
    for ch in hhmm:
        if ch == ":":
            draw_big_digit(fb, ":", cx, y, 24, h, t, cc)
            cx += 30
        else:
            draw_big_digit(fb, ch, cx, y, w, h, t, color)
            cx += w + 11


def draw_thin_clock(fb, hhmm, x, y, color=WHITE, accent=ICE):
    """Draw sleek Oblivion-style thin-stroke geometric digits (width ~330px, height 116px)."""
    w, h, t = 66, 116, 7
    cx = x
    for ch in hhmm:
        if ch == ":":
            # Glowing precision diamond/square colon dots
            fb.fill_rect(cx + 8, y + 32, 7, 7, accent)
            fb.fill_rect(cx + 8, y + 76, 7, 7, accent)
            cx += 26
        else:
            draw_big_digit(fb, ch, cx, y, w, h, t, color)
            cx += w + 10


def draw_circle(fb, cx, cy, r, color):
    """Midpoint circle outline (1px hairline)."""
    x = r
    y = 0
    err = 1 - x
    while x >= y:
        fb.pixel(cx + x, cy + y, color)
        fb.pixel(cx + y, cy + x, color)
        fb.pixel(cx - y, cy + x, color)
        fb.pixel(cx - x, cy + y, color)
        fb.pixel(cx - x, cy - y, color)
        fb.pixel(cx - y, cy - x, color)
        fb.pixel(cx + y, cy - x, color)
        fb.pixel(cx + x, cy - y, color)
        y += 1
        if err < 0:
            err += 2 * y + 1
        else:
            x -= 1
            err += 2 * (y - x) + 1


def draw_orbital_ticks(fb, cx, cy, r_in, r_out, count, base_col, active_idx=-1, active_col=ICE):
    """Draw radial Oblivion-style tick marks around a circle (0 = 12 o'clock, clockwise)."""
    step = (2.0 * math.pi) / count
    for i in range(count):
        ang = -math.pi / 2.0 + i * step
        ca = math.cos(ang)
        sa = math.sin(ang)
        ri = r_in - (5 if (i % 6 == 0) else 0)
        x0 = int(cx + ri * ca)
        y0 = int(cy + ri * sa)
        x1 = int(cx + r_out * ca)
        y1 = int(cy + r_out * sa)
        col = active_col if (active_idx >= 0 and i <= active_idx) else base_col
        fb.line(x0, y0, x1, y1, col)


def draw_hud_brackets(fb, x, y, w, h, color=TEAL, arm=16):
    """Draw sleek open corner brackets [   ] characteristic of Oblivion UIs."""
    x2 = x + w - 1
    y2 = y + h - 1
    # Top-left
    fb.hline(x, y, arm, color)
    fb.vline(x, y, arm, color)
    # Top-right
    fb.hline(x2 - arm + 1, y, arm, color)
    fb.vline(x2, y, arm, color)
    # Bottom-left
    fb.hline(x, y2, arm, color)
    fb.vline(x, y2 - arm + 1, arm, color)
    # Bottom-right
    fb.hline(x2 - arm + 1, y2, arm, color)
    fb.vline(x2, y2 - arm + 1, arm, color)


def draw_pip_box(fb, x, y, w, h, color=PIP_MID):
    """Draw classic Pip-Boy 3000 terminal frame (top/bottom rails with corner ticks)."""
    x2 = x + w - 1
    y2 = y + h - 1
    fb.hline(x, y, w, color)
    fb.hline(x, y + 1, w, color)
    fb.hline(x, y2 - 1, w, color)
    fb.hline(x, y2, w, color)
    tick = min(14, h // 3)
    fb.vline(x, y, tick, color)
    fb.vline(x + 1, y, tick, color)
    fb.vline(x2, y, tick, color)
    fb.vline(x2 - 1, y, tick, color)
    fb.vline(x, y2 - tick + 1, tick, color)
    fb.vline(x + 1, y2 - tick + 1, tick, color)
    fb.vline(x2, y2 - tick + 1, tick, color)
    fb.vline(x2 - 1, y2 - tick + 1, tick, color)


def draw_pip_bar(fb, x, y, w, h, ratio, col_on=PIP_BRIGHT, col_off=PIP_DARK, segs=12, gradient=False):
    """Draw segmented Pip-Boy HP/AP/RAD-style phosphor bar."""
    ratio = max(0.0, min(1.0, ratio))
    filled = int(ratio * segs + 0.5)
    gap = 3
    sw = max(4, (w - (segs - 1) * gap) // segs)
    for i in range(segs):
        sx = x + i * (sw + gap)
        if i < filled:
            if gradient:
                c = PIP_RAD if i < 3 else (PIP_WARN if i < 7 else PIP_BRIGHT)
            else:
                c = col_on
        else:
            c = col_off
        fb.fill_rect(sx, y, sw, h, c)


def draw_qr(fb, modules, cx=205, cy=220, scale=5, quiet=14):
    """Draw a 49x49 QR code centered at (cx, cy) with white quiet zone for instant phone scanning."""
    size = 49
    qr_px = size * scale
    box = qr_px + quiet * 2
    x0 = cx - box // 2
    y0 = cy - box // 2
    fb.fill_rect(x0, y0, box, box, WHITE)
    qx = x0 + quiet
    qy = y0 + quiet
    for row in range(size):
        ry = qy + row * scale
        off = row * size
        for col in range(size):
            if modules[off + col]:
                fb.fill_rect(qx + col * scale, ry, scale, scale, BLACK)


def draw_scanlines(fb, x, y, w, h, step=6):
    """Overlay subtle horizontal CRT scanlines (true black lines) for retro Pip-Boy glow."""
    for sy in range(y, y + h, step):
        fb.hline(x, sy, w, BLACK)


def draw_pip_tabs(fb, active_idx, ble_on=False):
    """Draw Pip-Boy 3000 top tab bar strictly inside top safe band (x=62..348, y=24..60)."""
    tabs = ("STAT", "RF", "MSG", "CFG")
    tx = 64
    y_line = 58
    fb.hline(62, y_line, 286, PIP_MID)
    fb.hline(62, y_line + 1, 286, PIP_MID)
    widths = (78, 56, 68, 68)
    for i, label in enumerate(tabs):
        tw = widths[i]
        if i == active_idx:
            # Subtle CRT glow fill + Vault-Tec gold active tab text inside raised notch
            fb.fill_rect(tx + 1, 27, tw - 2, y_line - 27, PIP_BG)
            fb.hline(tx, 26, tw, PIP_BRIGHT)
            fb.vline(tx, 26, y_line - 26, PIP_BRIGHT)
            fb.vline(tx + tw - 1, 26, y_line - 26, PIP_BRIGHT)
            fb.hline(tx + 1, y_line, tw - 2, BLACK)
            fb.hline(tx + 1, y_line + 1, tw - 2, BLACK)
            draw_text(fb, label, tx + 8, 34, PIP_WARN, 2)
        else:
            draw_text(fb, label, tx + 8, 34, PIP_MID, 2)
        tx += tw + 4


def draw_card(fb, x, y, w, h, bg=DGRAY, border=None):
    fb.fill_rect(x, y, w, h, bg)
    if border is not None:
        fb.rect(x, y, w, h, border)


def draw_bolt(fb, x, y, color=BLACK):
    """Draw a crisp 10x14 lightning bolt icon at (x, y) for USB/charging indication."""
    fb.line(x + 6, y, x + 2, y + 7, color)
    fb.line(x + 7, y, x + 3, y + 7, color)
    fb.hline(x + 2, y + 7, 6, color)
    fb.line(x + 7, y + 7, x + 3, y + 13, color)
    fb.line(x + 6, y + 7, x + 2, y + 13, color)


def draw_battery(fb, x, y, pct, charging=False, usb_power=False):
    plugged = charging or usb_power
    col = AMBER if plugged else (RED if pct < 20 else GREEN)
    fb.rect(x, y + 2, 36, 20, AMBER if plugged else WHITE)
    fb.fill_rect(x + 36, y + 7, 4, 10, AMBER if plugged else WHITE)
    fill_w = max(3, int((32 * max(0, min(100, pct))) / 100))
    fb.fill_rect(x + 2, y + 4, fill_w, 16, col)
    if plugged:
        draw_bolt(fb, x + 13, y + 5, BLACK)
    draw_text(fb, "%d%%" % pct, x + 44, y + 4, AMBER if plugged else WHITE, 2)


def draw_signal_bars(fb, x, y, rssi):
    """Draw 4-bar LoRa signal strength indicator from RSSI dBm."""
    if rssi is None:
        bars = 0
    elif rssi >= -85:
        bars = 4
    elif rssi >= -100:
        bars = 3
    elif rssi >= -112:
        bars = 2
    else:
        bars = 1
    col = GREEN if bars >= 3 else (AMBER if bars == 2 else (RED if bars == 1 else DGRAY))
    for i in range(4):
        bh = 6 + i * 5
        bx = x + i * 9
        by = y + (22 - bh)
        fb.fill_rect(bx, by, 6, bh, col if i < bars else DGRAY)


def draw_page_dots(fb, active_idx, total=3, cy=484, width=410, active_col=CYAN, inactive_col=GRAY):
    spacing = 20
    start_x = (width - (total - 1) * spacing) // 2
    for i in range(total):
        cx = start_x + i * spacing
        if i == active_idx:
            fb.fill_rect(cx - 5, cy - 5, 10, 10, active_col)
        else:
            fb.rect(cx - 4, cy - 4, 8, 8, inactive_col)


def draw_sparkline(fb, x, y, w, h, values, min_v=-130, max_v=-45, mono_col=None, border_col=DGRAY):
    """Plot rolling RSSI history bar/line chart."""
    fb.fill_rect(x, y, w, h, BLACK)
    fb.rect(x, y, w, h, border_col)
    if not values:
        msg = "No packets yet"
        sc = 2 if w >= 260 else 1
        tw = len(msg) * 8 * sc
        draw_text(fb, msg, x + max(4, (w - tw) // 2), y + (h - 8 * sc) // 2, mono_col or GRAY, sc)
        return
    bw = max(4, (w - 8) // 32)
    step = (w - 8) // 32
    span = max(1, max_v - min_v)
    for i, v in enumerate(values[-32:]):
        clamped = max(min_v, min(max_v, v))
        bh = max(3, int(((clamped - min_v) * (h - 8)) / span))
        bx = x + 4 + i * step
        by = y + h - 4 - bh
        if mono_col is not None:
            col = mono_col
        else:
            col = GREEN if v >= -90 else (CYAN if v >= -105 else (AMBER if v >= -116 else RED))
        fb.fill_rect(bx, by, bw - 1, bh, col)
