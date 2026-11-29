"""Host-side unit tests for multi-board support (T-Watch Ultra & T-Watch-S3)."""

import importlib
import os
import sys
import types
import unittest

FW_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "firmware"))
if FW_DIR not in sys.path:
    sys.path.insert(0, FW_DIR)


def _install_mp_shims():
    """Install minimal MicroPython shims (micropython, machine, framebuf, time ticks)."""
    if "micropython" not in sys.modules:
        mp = types.ModuleType("micropython")
        mp.const = lambda x: x
        sys.modules["micropython"] = mp

    mach = sys.modules.get("machine")
    if mach is None:
        mach = types.ModuleType("machine")
        sys.modules["machine"] = mach

    class _Pin:
        IN = 0
        OUT = 1
        PULL_UP = 2

        def __init__(self, *args, **kwargs):
            self._val = kwargs.get("value", 1)

        def value(self, v=None):
            if v is None:
                return self._val
            self._val = v

    class _PWM:
        def __init__(self, *args, **kwargs):
            self._duty = kwargs.get("duty_u16", 0)

        def duty_u16(self, v):
            self._duty = v

    class _SPI:
        def __init__(self, *args, **kwargs):
            pass

        def write(self, data):
            pass

    class _I2C:
        def __init__(self, *args, **kwargs):
            pass

    class _I2S:
        TX = 0
        MONO = 0

        def __init__(self, *args, **kwargs):
            pass

        def write(self, data):
            pass

        def deinit(self):
            pass

    class _RTC:
        def datetime(self, dt=None):
            return (2026, 11, 28, 5, 12, 34, 56, 0)

    for attr, cls_obj in (
        ("Pin", _Pin), ("PWM", _PWM), ("SPI", _SPI),
        ("I2C", _I2C), ("I2S", _I2S), ("RTC", _RTC),
    ):
        if not hasattr(mach, attr):
            setattr(mach, attr, cls_obj)

    if "framebuf" not in sys.modules:
        fb_mod = types.ModuleType("framebuf")
        fb_mod.RGB565 = 1

        class _FrameBuffer:
            def __init__(self, buf, w, h, fmt):
                self.buf = buf
                self.w = w
                self.h = h

            def fill(self, c):
                pass

            def pixel(self, x, y, c=None):
                return 0 if c is None else None

            def hline(self, x, y, w, c):
                pass

            def vline(self, x, y, h, c):
                pass

            def line(self, x1, y1, x2, y2, c):
                pass

            def rect(self, x, y, w, h, c):
                pass

            def fill_rect(self, x, y, w, h, c):
                pass

            def text(self, s, x, y, c):
                pass

        fb_mod.FrameBuffer = _FrameBuffer
        sys.modules["framebuf"] = fb_mod

    import time
    if not hasattr(time, "ticks_ms"):
        time.ticks_ms = lambda: int(time.monotonic() * 1000)
        time.ticks_diff = lambda a, b: a - b
        time.ticks_add = lambda a, b: a + b
        time.sleep_ms = lambda ms: None


class _FakeI2C:
    def __init__(self):
        self.mem = {}
        self.writes = []

    def writeto_mem(self, addr, reg, buf):
        data = bytes(buf)
        self.writes.append((addr, reg, data))
        for i, b in enumerate(data):
            self.mem[(addr, reg + i)] = b

    def readfrom_mem_into(self, addr, reg, buf):
        for i in range(len(buf)):
            buf[i] = self.mem.get((addr, reg + i), 0)


class TestMultiBoardSupport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _install_mp_shims()

    def test_axp2101_s3_charge_limit_and_rails(self):
        from hw.axp2101 import AXP2101, _REG_ICC_CHG, _REG_LDO_ONOFF0
        i2c = _FakeI2C()
        pmu = AXP2101(i2c)
        pmu.init_watch_s3()

        # Verify 100 mA charge cap (0x04) for the 470 mAh T-Watch-S3 battery
        self.assertEqual(i2c.mem[(0x34, _REG_ICC_CHG)], 0x04)

        # Verify ALDO2 (0x02), ALDO3 (0x04), ALDO4 (0x08), BLDO2 (0x20) ON; others OFF
        ldo_mask = i2c.mem[(0x34, _REG_LDO_ONOFF0)]
        self.assertEqual(ldo_mask, 0x02 | 0x04 | 0x08 | 0x20)

    def test_pcf8563_vs_pcf85063a_registers(self):
        from hw.pcf85063a import PCF85063A, PCF8563
        i2c = _FakeI2C()
        rtc_u = PCF85063A(i2c)
        rtc_s = PCF8563(i2c)

        rtc_u.datetime((2026, 11, 28, 5, 22, 15, 30))
        rtc_s.datetime((2026, 12, 1, 1, 9, 45, 5))

        # Ultra wrote starting at 0x04, S3 wrote starting at 0x02
        self.assertEqual(rtc_s.datetime(), (2026, 12, 1, 1, 9, 45, 5))
        # Ensure writes used distinct base registers
        regs = [reg for _, reg, _ in i2c.writes]
        self.assertIn(0x04, regs)
        self.assertIn(0x02, regs)

    def test_ft6336u_point_parsing(self):
        from hw.ft6336u import parse_ft6336_point
        # 1 touch, event=0 (press down), x=120 (0x078), y=200 (0x0C8)
        buf = bytes((0x01, 0x00, 0x78, 0x00, 0xC8))
        self.assertEqual(parse_ft6336_point(buf), (120, 200))

        # 0 touches -> None
        self.assertIsNone(parse_ft6336_point(bytes((0x00, 0x00, 0x78, 0x00, 0xC8))))

        # Lift-up event (bits 7:6 = 01 -> 0x40) -> None
        self.assertIsNone(parse_ft6336_point(bytes((0x01, 0x40, 0x78, 0x00, 0xC8))))

        # Coordinates out of bounds are clamped to 239
        self.assertEqual(parse_ft6336_point(bytes((0x01, 0x81, 0x2C, 0x01, 0x90))), (239, 239))

    def test_board_selector_and_traits(self):
        # Test S3 selection via board_id module
        mod_id = types.ModuleType("board_id")
        mod_id.BOARD = "twatch_s3"
        sys.modules["board_id"] = mod_id
        sys.modules.pop("hw.board", None)
        import hw.board as b_s3
        self.assertEqual(b_s3.BOARD, "twatch_s3")
        self.assertEqual(b_s3.WatchBoard.SCREEN_W, 240)
        self.assertEqual(b_s3.WatchBoard.SCREEN_H, 240)
        self.assertFalse(b_s3.WatchBoard.HAS_GNSS)
        self.assertFalse(b_s3.WatchBoard.HAS_BOOT_BTN)
        cfg = b_s3.WatchBoard().lora_board_config()
        self.assertEqual((cfg["sck_pin"], cfg["miso_pin"], cfg["mosi_pin"], cfg["cs_pin"]), (3, 4, 1, 5))
        self.assertEqual((cfg["reset_pin"], cfg["busy_pin"], cfg["dio1_pin"]), (8, 7, 9))

        # Test Ultra default when board_id is absent
        sys.modules.pop("board_id", None)
        sys.modules.pop("hw.board", None)
        import hw.board as b_ultra
        self.assertEqual(b_ultra.BOARD, "twatch_ultra")
        self.assertEqual(b_ultra.WatchBoard.SCREEN_W, 410)
        self.assertEqual(b_ultra.WatchBoard.SCREEN_H, 502)
        self.assertTrue(b_ultra.WatchBoard.HAS_GNSS)
        self.assertTrue(b_ultra.WatchBoard.HAS_BOOT_BTN)

    def test_faces_240_render_all_themes_and_pages(self):
        import framebuf
        from app.state import WatchState
        from ui.faces_240 import WatchUI

        class _MockDisplay:
            def __init__(self):
                self.width = 240
                self.height = 240
                self.fb = framebuf.FrameBuffer(bytearray(240 * 240 * 2), 240, 240, framebuf.RGB565)
                self.flushes = 0

            def flush(self):
                self.flushes += 1

        class _MockRTC:
            def datetime(self):
                return (2026, 11, 28, 5, 14, 35, 22)

        class _MockBoard:
            display = _MockDisplay()
            rtc = _MockRTC()

        st = WatchState()
        st.watch_hash_hex = "a1b2c3d4e5f60718293a"
        st.watch_qr = bytearray(49 * 49)
        st.last_rssi = -92
        st.last_snr = 6.5
        st.noise_floor = -114
        st.rssi_history = [-102, -98, -92]
        st.record_peer("deadbeef01", "BaseNode", -88, 7.2)
        st.add_alert("deadbeef01", "Ping", "Hello S3")

        ui = WatchUI(_MockBoard(), st)
        self.assertEqual(ui.num_faces, 5)
        for theme in ("fallout", "oblivion", "classic"):
            st.theme = theme
            for face in range(5):
                ui.face = face
                ui.render()

        # Empty sparkline on 240x240 must stay inside [0..239]
        st.rssi_history = []
        ui.face = 1
        ui.render()

        # QR overlay, pairing PIN, and toast
        st.show_qr = True
        ui.render()
        st.show_qr = False
        st.pairing_pin = "123456"
        ui.render()
        st.pairing_pin = None

        # Ensure Settings tap maps cover face 3 (CFG) & face 4 (PWR) with no gps_sync on S3
        ui.face = 3
        self.assertEqual(ui.handle_settings_tap(120, 55), "toggle_theme")
        self.assertEqual(ui.handle_settings_tap(60, 115), "toggle_haptics")
        self.assertEqual(ui.handle_settings_tap(180, 115), "toggle_chimes")
        self.assertEqual(ui.handle_settings_tap(120, 180), "cycle_brightness")
        ui.face = 4
        self.assertEqual(ui.handle_settings_tap(60, 60), "toggle_ble")
        self.assertEqual(ui.handle_settings_tap(180, 60), "toggle_wrist")
        self.assertEqual(ui.handle_settings_tap(120, 130), "announce")
        self.assertIsNone(ui.handle_settings_tap(120, 190))


if __name__ == "__main__":
    unittest.main()
