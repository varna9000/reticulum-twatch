"""Unit tests for full-screen scrollable message viewer (Ultra 410x502 & S3 240x240)."""

import os
import sys
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FW = os.path.join(ROOT, "firmware")
if FW not in sys.path:
    sys.path.insert(0, FW)


def _install_mp_shims():
    if not hasattr(time, "ticks_ms"):
        time.ticks_ms = lambda: int(time.monotonic() * 1000)
    if not hasattr(time, "ticks_add"):
        time.ticks_add = lambda a, b: a + b
    if not hasattr(time, "ticks_diff"):
        time.ticks_diff = lambda a, b: a - b

    if "framebuf" not in sys.modules:
        mod_fb = types.ModuleType("framebuf")
        mod_fb.RGB565 = 1

        class _FakeFrameBuffer:
            def __init__(self, buf, w, h, fmt):
                self.w = w
                self.h = h
                self.calls = []

            def fill(self, c):
                self.calls.append(("fill", c))

            def pixel(self, x, y, c=None):
                return 0

            def hline(self, x, y, w, c):
                self.calls.append(("hline", x, y, w, c))

            def vline(self, x, y, h, c):
                self.calls.append(("vline", x, y, h, c))

            def line(self, x1, y1, x2, y2, c):
                self.calls.append(("line", x1, y1, x2, y2, c))

            def rect(self, x, y, w, h, c):
                self.calls.append(("rect", x, y, w, h, c))

            def fill_rect(self, x, y, w, h, c):
                self.calls.append(("fill_rect", x, y, w, h, c))

            def text(self, s, x, y, c=1):
                self.calls.append(("text", s, x, y, c))

        mod_fb.FrameBuffer = _FakeFrameBuffer
        sys.modules["framebuf"] = mod_fb


class _MockBoard:
    def __init__(self, width, height):
        import framebuf

        class _Disp:
            def __init__(self):
                self.width = width
                self.height = height
                self.fb = framebuf.FrameBuffer(bytearray(width * height * 2), width, height, framebuf.RGB565)
                self.flushes = 0

            def flush(self):
                self.flushes += 1

        class _RTC:
            def datetime(self):
                return (2026, 11, 29, 6, 21, 15, 0)

        self.display = _Disp()
        self.rtc = _RTC()


class TestAlertViewer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _install_mp_shims()

    def test_wrap_text_words_newlines_and_long_tokens(self):
        from ui.gfx import wrap_text

        self.assertEqual(wrap_text("", 10), [""])
        self.assertEqual(wrap_text("hello world from watch", 12), ["hello world", "from watch"])
        self.assertEqual(wrap_text("line1\n\nline3", 20), ["line1", "", "line3"])
        self.assertEqual(wrap_text("supercalifragilistic", 8), ["supercal", "ifragili", "stic"])
        # Non-ASCII stripped cleanly while keeping printable ASCII
        self.assertEqual(wrap_text("hi \U0001f600 there!", 20), ["hi there!"])

    def test_state_open_scroll_close_and_new_alert_stability(self):
        from app.state import WatchState

        st = WatchState()
        st.add_alert("peer1", "First", "Long message body")
        st.add_alert("peer2", "Second", "Another message")
        self.assertEqual(st.unread_count, 2)

        target = st.alerts[1]
        st.open_alert(target)
        self.assertIs(st.active_alert, target)
        self.assertEqual(st.alert_scroll, 0)
        self.assertFalse(target["unread"])
        self.assertEqual(st.unread_count, 1)

        # Scroll down and clamp
        self.assertTrue(st.scroll_alert(5, 8))
        self.assertEqual(st.alert_scroll, 5)
        self.assertTrue(st.scroll_alert(5, 8))
        self.assertEqual(st.alert_scroll, 8)
        self.assertFalse(st.scroll_alert(5, 8))

        # Scroll back up and clamp at 0
        self.assertTrue(st.scroll_alert(-5, 8))
        self.assertEqual(st.alert_scroll, 3)
        self.assertTrue(st.scroll_alert(-5, 8))
        self.assertEqual(st.alert_scroll, 0)
        self.assertFalse(st.scroll_alert(-5, 8))

        # New incoming alert shifts self.alerts indices, but active_alert stays the same dict
        st.add_alert("peer3", "Third", "Newest")
        self.assertIs(st.active_alert, target)

        st.close_alert()
        self.assertIsNone(st.active_alert)
        self.assertEqual(st.alert_scroll, 0)

    def test_ultra_alert_tap_scroll_close_and_render(self):
        from app.state import WatchState
        from ui.faces import WatchUI

        st = WatchState()
        long_msg = " ".join(["Packet%02d received over LoRa mesh network." % i for i in range(1, 20)])
        st.add_alert("deadbeef01", "Long Report", long_msg)
        st.add_alert("cafebabe02", "Short", "Hi")

        board = _MockBoard(410, 502)
        ui = WatchUI(board, st)
        ui.face = 2

        # Tap hitboxes for boxes 0 and 1 (box 2 has no alert)
        self.assertEqual(ui.handle_alerts_tap(200, 100), 0)
        self.assertEqual(ui.handle_alerts_tap(200, 210), 1)
        self.assertIsNone(ui.handle_alerts_tap(200, 310))
        self.assertIsNone(ui.handle_alerts_tap(200, 410))

        # Open long alert (index 1 because add_alert prepends)
        st.open_alert(st.alerts[1])
        lines = ui.alert_wrapped_lines(st.active_alert)
        self.assertGreater(len(lines), ui.ALERT_VISIBLE_LINES)

        # Render across all themes at top, mid, and bottom scroll
        for theme in ("fallout", "oblivion", "classic"):
            st.theme = theme
            st.alert_scroll = 0
            ui.render()
            self.assertTrue(ui.scroll_alert(1))
            ui.render()
            while ui.scroll_alert(1):
                pass
            ui.render()
            self.assertTrue(ui.scroll_alert(-1))
            ui.render()

        # Close button tap check
        self.assertTrue(ui.is_alert_close_tap(205, 420))
        self.assertFalse(ui.is_alert_close_tap(205, 200))

    def test_s3_alert_tap_scroll_close_and_render(self):
        from app.state import WatchState
        from ui.faces_240 import WatchUI

        st = WatchState()
        long_msg = " ".join(["Line %02d of a very long Reticulum LXMF message for S3." % i for i in range(1, 16)])
        st.add_alert("deadbeef01", "Long S3", long_msg)

        board = _MockBoard(240, 240)
        ui = WatchUI(board, st)
        ui.face = 2

        self.assertEqual(ui.handle_alerts_tap(120, 50), 0)
        self.assertIsNone(ui.handle_alerts_tap(120, 100))

        st.open_alert(st.alerts[0])
        lines = ui.alert_wrapped_lines(st.active_alert)
        self.assertGreater(len(lines), ui.ALERT_VISIBLE_LINES)

        for theme in ("fallout", "oblivion", "classic"):
            st.theme = theme
            st.alert_scroll = 0
            ui.render()
            self.assertTrue(ui.scroll_alert(1))
            ui.render()

        self.assertTrue(ui.is_alert_close_tap(120, 210))
        self.assertFalse(ui.is_alert_close_tap(120, 100))


if __name__ == "__main__":
    unittest.main()
