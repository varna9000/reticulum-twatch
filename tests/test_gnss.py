"""Host-side unit tests for MIA-M10Q NMEA parsing and timezone offset."""

import sys
import types
import unittest

# Stub MicroPython modules
for mod_name in ("uasyncio", "machine"):
    if mod_name not in sys.modules:
        m = types.ModuleType(mod_name)
        m.Pin = object
        m.UART = object
        sys.modules[mod_name] = m

sys.path.insert(0, "firmware")
from hw.gnss import nmea_checksum_ok, parse_rmc_utc, parse_gga_sats, parse_gsv_signal_sats, apply_tz_offset


def _make_nmea(body):
    c = 0
    for ch in body:
        c ^= ord(ch)
    return "$%s*%02X" % (body, c)


class TestGNSS(unittest.TestCase):
    def test_valid_gnrmc_and_tz_rollover(self):
        # 2026-11-28 23:15:42 UTC -> UTC+2 = 2026-11-29 01:15:42
        sent = _make_nmea("GNRMC,231542.00,A,4241.8000,N,02319.3000,E,0.0,,281126,,,A")
        self.assertTrue(nmea_checksum_ok(sent))
        utc = parse_rmc_utc(sent)
        self.assertEqual(utc, (2026, 11, 28, 23, 15, 42))
        yr, mo, dy, wd, hr, mn, sc = apply_tz_offset(utc, 2)
        self.assertEqual((yr, mo, dy, hr, mn, sc), (2026, 11, 29, 1, 15, 42))

    def test_rejects_void_fix_and_bad_checksum(self):
        void_sent = _make_nmea("GNRMC,120000.00,V,,,,,,,281126,,,N")
        self.assertIsNone(parse_rmc_utc(void_sent))
        # Time-only sync accepts populated UTC time + date (>=2026) once satellites are in view
        self.assertEqual(parse_rmc_utc(void_sent, allow_time_only=True), (2026, 11, 28, 12, 0, 0))
        empty_sent = _make_nmea("GNRMC,,V,,,,,,,,,,N,V")
        self.assertIsNone(parse_rmc_utc(empty_sent, allow_time_only=True))
        self.assertIsNone(parse_rmc_utc("$GNRMC,120000.00,A,,,,,,,281126,,,A*00"))

    def test_satellite_count_parsing(self):
        gga = _make_nmea("GNGGA,120000.00,4241.8,N,02319.3,E,1,07,1.2,550.0,M,,,,")
        self.assertEqual(parse_gga_sats(gga), 7)
        # 3 satellites listed: PRN 01 has SNR=35 (>0), PRN 02 has empty SNR, PRN 03 has SNR=0
        gsv = _make_nmea("GPGSV,2,1,05,01,40,120,35,02,55,210,,03,12,300,00")
        self.assertEqual(parse_gsv_signal_sats(gsv), ("GP", 1, ["01"]))

    def test_sync_clock_uses_uart1_and_cleans_up_on_uart_error(self):
        # Regression test for GitHub Issue #2:
        # 1. Must open UART(1, tx=Pin(43), rx=Pin(44)) instead of UART(2) (which throws ESP_FAIL).
        # 2. If UART init fails, BLDO1 must still power off and state.gnss_active must reset to False.
        import asyncio
        import time
        import hw.gnss as gnss_mod

        if not hasattr(time, "ticks_ms"):
            time.ticks_ms = lambda: int(time.monotonic() * 1000)
            time.ticks_add = lambda a, b: a + b
            time.ticks_diff = lambda a, b: a - b

        uart_calls = []
        pin_calls = []
        ldo_calls = []

        class _FakePin:
            IN = 0
            def __init__(self, pid, mode=None):
                self.pid = pid
                pin_calls.append((pid, mode))

        class _BoomUART:
            def __init__(self, uid, **kw):
                uart_calls.append((uid, kw))
                raise OSError("ESP_FAIL")

        async def _sleep_ms(ms):
            await asyncio.sleep(0)

        orig_uart = gnss_mod.UART
        orig_pin = gnss_mod.Pin
        orig_asyncio = gnss_mod.asyncio
        gnss_mod.UART = _BoomUART
        gnss_mod.Pin = _FakePin
        gnss_mod.asyncio = types.SimpleNamespace(sleep_ms=_sleep_ms)
        try:
            board = types.SimpleNamespace(
                pmu=types.SimpleNamespace(set_ldo=lambda n, mv, en: ldo_calls.append((n, mv, en))),
            )
            state = types.SimpleNamespace(gnss_active=False, gnss_sats=0, gnss_synced=False, dirty=False)
            with self.assertRaises(OSError):
                asyncio.run(gnss_mod.sync_clock_once(board, state, tz_offset_hours=2, timeout_s=1))

            # Must have attempted UART(1) with explicit TX=43 and RX=44
            self.assertEqual(len(uart_calls), 1)
            uid, kw = uart_calls[0]
            self.assertEqual(uid, 1)
            self.assertEqual(kw["tx"].pid, 43)
            self.assertEqual(kw["rx"].pid, 44)
            # Cleanup MUST have turned BLDO1 back off, released pins, and cleared gnss_active
            self.assertEqual(ldo_calls, [("BLDO1", 3300, True), ("BLDO1", 3300, False)])
            self.assertFalse(state.gnss_active)
            released = [p for p, m in pin_calls if m == _FakePin.IN]
            self.assertIn(43, released)
            self.assertIn(44, released)
            self.assertIn(13, released)
        finally:
            gnss_mod.UART = orig_uart
            gnss_mod.Pin = orig_pin
            gnss_mod.asyncio = orig_asyncio


if __name__ == "__main__":
    unittest.main()
