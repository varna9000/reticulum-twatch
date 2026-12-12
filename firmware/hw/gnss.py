"""One-shot u-blox MIA-M10Q GNSS clock sync for LilyGO T-Watch Ultra.

Powers on AXP2101 BLDO1 (3.3V), listens on UART1 (38400 baud, RX=44, TX=43)
for a valid NMEA $GNRMC/$GPRMC fix, sets the PCF85063A hardware RTC with
the configured timezone offset, and immediately powers BLDO1 off.
"""

import time
import uasyncio as asyncio
from machine import Pin, UART

GNSS_TX_PIN = 43
GNSS_RX_PIN = 44
GNSS_BAUD = 38400


def nmea_checksum_ok(line):
    """Verify standard NMEA *XX XOR checksum."""
    if not line.startswith("$") or "*" not in line:
        return False
    body, chk = line[1:].split("*", 1)
    if len(chk) < 2:
        return False
    try:
        expected = int(chk[:2], 16)
    except ValueError:
        return False
    calc = 0
    for ch in body:
        calc ^= ord(ch)
    return calc == expected


def parse_rmc_utc(line, allow_time_only=False):
    """Parse checksum-verified $GNRMC/$GPRMC -> (year, month, day, hour, minute, second) UTC or None.

    When allow_time_only=True, also accepts status=='V' once the MIA-M10Q has decoded
    both UTC time and a valid date (>= 2026) from satellites (before a full 3D fix).
    """
    line = line.strip()
    if not (line.startswith("$GNRMC,") or line.startswith("$GPRMC,")):
        return None
    if not nmea_checksum_ok(line):
        return None
    parts = line.split("*")[0].split(",")
    if len(parts) < 10:
        return None
    # parts[1]=hhmmss.ss, parts[2]=status ('A'=3D fix, 'V'=time-only/void), parts[9]=ddmmyy
    t_str = parts[1]
    status = parts[2]
    d_str = parts[9]
    if len(t_str) < 6 or len(d_str) != 6:
        return None
    if status != "A" and not (allow_time_only and status == "V"):
        return None
    try:
        hr = int(t_str[0:2])
        mn = int(t_str[2:4])
        sc = int(t_str[4:6])
        dy = int(d_str[0:2])
        mo = int(d_str[2:4])
        yr = 2000 + int(d_str[4:6])
    except ValueError:
        return None
    min_yr = 2026 if status != "A" else 2024
    if not (min_yr <= yr <= 2099 and 1 <= mo <= 12 and 1 <= dy <= 31 and 0 <= hr <= 23 and 0 <= mn <= 59 and 0 <= sc <= 59):
        return None
    return (yr, mo, dy, hr, mn, sc)


def parse_gga_sats(line):
    """Parse $GNGGA/$GPGGA satellite count (field 7) -> int or None."""
    line = line.strip()
    if not (line.startswith("$GNGGA,") or line.startswith("$GPGGA,")):
        return None
    if not nmea_checksum_ok(line):
        return None
    parts = line.split("*")[0].split(",")
    if len(parts) < 8 or not parts[7]:
        return None
    try:
        return int(parts[7])
    except ValueError:
        return None


def parse_gsv_signal_sats(line):
    """Parse $xxGSV -> (talker, msg_num, [prn_with_snr_gt_0, ...]) or None.

    Counts ONLY satellites with actual received RF signal (SNR / C/N0 > 0 dB-Hz),
    ignoring predicted/almanac-only satellites with empty or 0 SNR.
    """
    line = line.strip()
    if len(line) < 10 or not line.startswith("$") or line[3:7] != "GSV,":
        return None
    if not nmea_checksum_ok(line):
        return None
    parts = line.split("*")[0].split(",")
    if len(parts) < 4:
        return None
    try:
        msg_num = int(parts[2])
    except ValueError:
        return None
    talker = line[1:3]
    tracked = []
    # Satellites appear in groups of 4: (prn, elev, azim, snr) starting at parts[4]
    idx = 4
    while idx + 3 < len(parts):
        prn = parts[idx]
        snr_s = parts[idx + 3]
        if prn and snr_s:
            try:
                if int(snr_s) > 0:
                    tracked.append(prn)
            except ValueError:
                pass
        idx += 4
    return (talker, msg_num, tracked)


def apply_tz_offset(utc_tuple, tz_offset_hours):
    """Apply timezone offset (hours, int or float) -> (yr, mo, dy, wday, hr, mn, sc)."""
    yr, mo, dy, hr, mn, sc = utc_tuple
    try:
        # MicroPython time.mktime takes an 8-tuple
        sec = time.mktime((yr, mo, dy, hr, mn, sc, 0, 0))
    except TypeError:
        # CPython host tests take a 9-tuple
        sec = time.mktime((yr, mo, dy, hr, mn, sc, 0, 0, 0))
    sec += int(tz_offset_hours * 3600)
    tm = time.localtime(sec)
    # tm: (year, month, mday, hour, minute, second, weekday, yearday)
    return (tm[0], tm[1], tm[2], tm[6], tm[3], tm[4], tm[5])


async def sync_clock_once(board, state, tz_offset_hours=0, timeout_s=90):
    """Power on MIA-M10Q, wait up to timeout_s for valid UTC time, set RTC, power off."""
    print("GNSS: powering on BLDO1 for one-shot clock sync (timeout %ds)" % timeout_s)
    state.gnss_active = True
    state.gnss_sats = 0
    state.dirty = True

    uart = None
    buf = b""
    deadline = time.ticks_add(time.ticks_ms(), int(timeout_s * 1000))
    synced = False
    gsv_by_talker = {}

    try:
        board.pmu.set_ldo("BLDO1", 3300, True)
        await asyncio.sleep_ms(200)
        # Use UART1 with explicit TX=43/RX=44 (UART2 fails with ESP_FAIL on ESP32-S3, and
        # omitting tx= would claim default UART1 TX GPIO10 which is SPK_WCLK on Ultra).
        uart = UART(
            1,
            baudrate=GNSS_BAUD,
            tx=Pin(GNSS_TX_PIN),
            rx=Pin(GNSS_RX_PIN),
            timeout=0,
            timeout_char=5,
            rxbuf=1024,
        )
        while time.ticks_diff(deadline, time.ticks_ms()) > 0:
            raw = uart.read()
            if raw:
                buf += raw
                if len(buf) > 2048:
                    buf = buf[-1024:]
                while b"\n" in buf:
                    line_b, buf = buf.split(b"\n", 1)
                    try:
                        line = line_b.decode("ascii", "ignore")
                    except Exception:
                        continue
                    # Track live satellite count (used from GGA or SNR>0 tracked from GSV)
                    sats = parse_gga_sats(line)
                    if sats is not None and sats > 0:
                        if state.gnss_sats != sats:
                            state.gnss_sats = sats
                            state.dirty = True
                    else:
                        gsv = parse_gsv_signal_sats(line)
                        if gsv is not None:
                            talker, msg_num, prns = gsv
                            if msg_num == 1 or talker not in gsv_by_talker:
                                gsv_by_talker[talker] = set(prns)
                            else:
                                gsv_by_talker[talker].update(prns)
                            tot = sum(len(s) for s in gsv_by_talker.values())
                            if state.gnss_sats != tot:
                                state.gnss_sats = tot
                                state.dirty = True
                    utc = parse_rmc_utc(line, allow_time_only=(state.gnss_sats >= 1))
                    if utc is not None:
                        old_t = time.time()
                        yr, mo, dy, wd, hr, mn, sc = apply_tz_offset(utc, tz_offset_hours)
                        board.set_datetime(yr, mo, dy, wd, hr, mn, sc)
                        shift = time.time() - old_t
                        if abs(shift) > 2:
                            try:
                                from urns import Transport
                                for hook in getattr(Transport, "clock_shift_hooks", ()):
                                    hook(shift)
                            except Exception:
                                pass
                        print("GNSS: RTC synced -> %04d-%02d-%02d %02d:%02d:%02d (UTC%+g)" % (
                            yr, mo, dy, hr, mn, sc, tz_offset_hours
                        ))
                        state.gnss_synced = True
                        state.toast = (
                            "GPS SYNC",
                            "%02d:%02d:%02d" % (hr, mn, sc),
                            time.ticks_add(time.ticks_ms(), 3000),
                        )
                        state.dirty = True
                        board.buzz_click()
                        synced = True
                        break
            if synced:
                break
            await asyncio.sleep_ms(250)
    finally:
        if uart is not None:
            try:
                uart.deinit()
            except Exception:
                pass
        board.pmu.set_ldo("BLDO1", 3300, False)
        # Release GNSS pins to high-Z so ESP32 never back-feeds unpowered MIA-M10Q
        for p in (GNSS_TX_PIN, GNSS_RX_PIN, 13):
            try:
                Pin(p, Pin.IN)
            except Exception:
                pass
        state.gnss_active = False
        state.dirty = True
        print("GNSS: powered off BLDO1 (synced=%s, sats=%d)" % (synced, state.gnss_sats))

    return synced
