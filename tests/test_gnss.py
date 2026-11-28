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


if __name__ == "__main__":
    unittest.main()
