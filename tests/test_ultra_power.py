"""Host-side unit tests for T-Watch Ultra deep-sleep & power optimizations."""

import os
import sys
import types
import unittest

FW_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "firmware"))
if FW_DIR not in sys.path:
    sys.path.insert(0, FW_DIR)

from test_boards import _install_mp_shims, _FakeI2C


class _TrackingPin:
    IN = 0
    OUT = 1
    PULL_UP = 2
    IRQ_FALLING = 1
    IRQ_RISING = 2

    def __init__(self, pin_id=0, mode=0, pull=None, value=1):
        self.pin_id = pin_id
        self._val = value
        self.irq_handler = None
        self.irq_trigger = None

    def value(self, v=None):
        if v is None:
            return self._val
        self._val = v

    def irq(self, trigger=0, handler=None):
        self.irq_trigger = trigger
        self.irq_handler = handler

    def fire_irq(self):
        if self.irq_handler is not None:
            self.irq_handler(self)


class _TrackingSPI:
    instances = []

    def __init__(self, *args, **kwargs):
        self.writes = []
        self.deinited = False
        _TrackingSPI.instances.append(self)

    def write(self, data):
        self.writes.append(bytes(data))

    def deinit(self):
        self.deinited = True


class _ExtendedFakeI2C(_FakeI2C):
    def __init__(self):
        super().__init__()
        self.raw_writes = []
        self.reads = 0

    def writeto(self, addr, buf, stop=True):
        self.raw_writes.append((addr, bytes(buf), stop))

    def readfrom_into(self, addr, buf):
        self.reads += 1
        for i in range(len(buf)):
            buf[i] = 0

    def readfrom_mem_into(self, addr, reg, buf):
        self.reads += 1
        super().readfrom_mem_into(addr, reg, buf)


class TestUltraPowerOptimizations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _install_mp_shims()
        import time
        if not hasattr(time, "sleep_ms"):
            time.sleep_ms = lambda ms: None

    def test_axp2101_ultra_adc_and_sleep_rails(self):
        from hw.axp2101 import AXP2101, _REG_ADC_EN, _REG_LDO_ONOFF0
        i2c = _ExtendedFakeI2C()
        pmu = AXP2101(i2c)
        pmu.init_watch()

        # Active ADC mask only enables VBAT + TS + VBUS (0x07), not all 6 ADCs
        self.assertEqual(i2c.mem[(0x34, _REG_ADC_EN)], 0x07)

        # Sleep ADC mask drops to VBAT-only (0x01)
        pmu.set_sleep_adcs(True)
        self.assertEqual(i2c.mem[(0x34, _REG_ADC_EN)], 0x01)
        pmu.set_sleep_adcs(False)
        self.assertEqual(i2c.mem[(0x34, _REG_ADC_EN)], 0x07)

        # Sleep rails keep ALDO2 (Display, avoids +600 uA back-feed) + ALDO3 (LoRa) only
        pmu.ensure_ultra_sleep_rails(keep_imu=False, keep_gnss=False)
        self.assertEqual(i2c.mem[(0x34, _REG_LDO_ONOFF0)], 0x02 | 0x04)

        # With wrist-wake IMU active, ALDO4 (0x08) is kept on
        pmu.ensure_ultra_sleep_rails(keep_imu=True, keep_gnss=False)
        self.assertEqual(i2c.mem[(0x34, _REG_LDO_ONOFF0)], 0x02 | 0x04 | 0x08)

        # With GNSS active, BLDO1 (0x10) is kept on
        pmu.ensure_ultra_sleep_rails(keep_imu=False, keep_gnss=True)
        self.assertEqual(i2c.mem[(0x34, _REG_LDO_ONOFF0)], 0x02 | 0x04 | 0x10)

    def test_co5300_deep_standby_and_spi_deinit(self):
        import hw.co5300 as co5300_mod
        orig_spi = co5300_mod.SPI
        orig_pin = co5300_mod.Pin
        _TrackingSPI.instances.clear()
        co5300_mod.SPI = _TrackingSPI
        co5300_mod.Pin = _TrackingPin
        try:
            disp = co5300_mod.CO5300()
            spi1 = disp._spi
            self.assertFalse(spi1.deinited)

            disp.sleep()
            self.assertTrue(disp._asleep)
            self.assertTrue(spi1.deinited)
            self.assertIsNone(disp._spi)

            # Verify 0x28 (Display Off) and 0x10 (Sleep In) were sent (no 0x4F DSTB lockup)
            cmds = [w[2] for w in spi1.writes if len(w) == 4 and w[0] == 0x02]
            self.assertIn(0x28, cmds)
            self.assertIn(0x10, cmds)
            self.assertNotIn(0x4F, cmds)

            # Verify set_brightness / flush / flush_rect are safe no-ops while asleep
            disp.set_brightness(120)
            disp.flush()
            disp.flush_rect(0, 0, 20, 20)
            self.assertEqual(disp._brightness, 120)

            # Wake must re-create SPI and send 0x11 (Sleep Out) + 0x29 (Display On)
            disp.wake()
            self.assertFalse(disp._asleep)
            self.assertIsNotNone(disp._spi)
            self.assertIsNot(disp._spi, spi1)
            wake_cmds = [w[2] for w in disp._spi.writes if len(w) == 4 and w[0] == 0x02]
            self.assertIn(0x11, wake_cmds)
            self.assertIn(0x29, wake_cmds)
        finally:
            co5300_mod.SPI = orig_spi
            co5300_mod.Pin = orig_pin

    def test_cst9217_deep_sleep_and_irq_gating(self):
        import hw.cst9217 as cst_mod
        orig_pin = cst_mod.Pin
        cst_mod.Pin = _TrackingPin
        try:
            i2c = _ExtendedFakeI2C()
            touch = cst_mod.CST9217(i2c, int_pin=12)

            # Idle with INT high and no IRQ fired -> zero I2C reads
            self.assertIsNone(touch.read_point())
            self.assertEqual(i2c.reads, 0)

            # After falling-edge IRQ fires, read_point performs I2C read
            touch._irq.fire_irq()
            touch.read_point()
            self.assertEqual(i2c.reads, 1)

            # reset_state clears gesture tracking cleanly
            touch._down = True
            touch.reset_state()
            self.assertFalse(touch._down)
            self.assertFalse(touch._irq_fired)
        finally:
            cst_mod.Pin = orig_pin

    def test_bhi260_suspend_resume_and_irq_gating(self):
        import hw.bhi260 as bhi_mod
        orig_pin = bhi_mod.Pin
        bhi_mod.Pin = _TrackingPin
        try:
            i2c = _ExtendedFakeI2C()
            pmu = types.SimpleNamespace(set_ldo=lambda *a, **k: None)
            imu = bhi_mod.BHI260AP(i2c, pmu)
            imu.ready = True
            imu.irq.value(0)

            # INT low and no IRQ pending -> poll_wrist_wake skips I2C completely
            self.assertFalse(imu.poll_wrist_wake())
            self.assertEqual(i2c.reads, 0)

            # Suspend sets 0 Hz and prevents polling
            imu.suspend()
            self.assertTrue(imu._suspended)
            imu.irq.fire_irq()
            reads_after_suspend = i2c.reads
            self.assertFalse(imu.poll_wrist_wake())
            self.assertEqual(i2c.reads, reads_after_suspend)

            # Resume re-enables 12.5 Hz with 200 ms FIFO batching
            imu.resume()
            self.assertFalse(imu._suspended)
            # Last command write to _REG_CHAN_CMD (0x00) should include latency=200 (0xC8)
            cmd_writes = [data for _, reg, data in i2c.writes if reg == 0x00]
            self.assertTrue(len(cmd_writes) >= 2)
            self.assertEqual(cmd_writes[-1][9], 200)
        finally:
            bhi_mod.Pin = orig_pin

    def test_ultra_board_pmu_irq_gating_and_sleep_cycle(self):
        import hw.board_twatch_ultra as ultra_mod
        from hw.axp2101 import AXP2101, _REG_ADC_EN, _REG_LDO_ONOFF0
        from hw.xl9555 import XL9555, PIN_DRV_EN, PIN_TOUCH_RST
        from hw.drv2605 import DRV2605, _REG_MODE

        orig_pin = ultra_mod.Pin
        ultra_mod.Pin = _TrackingPin
        try:
            i2c = _ExtendedFakeI2C()
            b = ultra_mod.TWatchUltra()
            b.i2c = i2c
            b.pmu = AXP2101(i2c)
            b.pmu.init_watch()
            b.io = XL9555(i2c)
            b.drv = DRV2605(i2c)
            b._drv_enabled = True
            b.boot_btn = _TrackingPin(0, value=1)
            b._pmu_irq_pin = _TrackingPin(7, value=1)
            b._pmu_irq_pin.irq(trigger=_TrackingPin.IRQ_FALLING, handler=b._on_pmu_irq)

            slept = []
            reset_called = []
            b.touch = types.SimpleNamespace(
                sleep=lambda: slept.append(True),
                reset_state=lambda: reset_called.append(True),
            )
            imu_events = []
            b.imu = types.SimpleNamespace(
                ready=True,
                resume=lambda: imu_events.append("resume"),
                suspend=lambda: imu_events.append("suspend"),
                reset_wake_state=lambda: imu_events.append("reset"),
                set_wake_callback=lambda cb: None,
            )

            # poll_button does ZERO I2C reads when PMU_IRQ is idle (high)
            reads_before = i2c.reads
            self.assertIsNone(b.poll_button())
            self.assertEqual(i2c.reads, reads_before)

            # When PMU_IRQ fires, poll_button reads AXP2101 IRQ status
            b._pmu_irq_pin.fire_irq()
            b.poll_button()
            self.assertGreater(i2c.reads, reads_before)

            # enter_sleep_hw holds TOUCH_RST=0, DRV2605 standby + EN=0, ADCs=0x01, resumes IMU
            b.enter_sleep_hw(wrist_wake=True, gnss_active=False)
            self.assertEqual(reset_called, [True])
            self.assertEqual((b.io._out >> PIN_TOUCH_RST) & 1, 0)
            self.assertFalse(b._drv_enabled)
            self.assertEqual((b.io._out >> PIN_DRV_EN) & 1, 0)
            self.assertEqual(i2c.mem[(0x5A, _REG_MODE)], 0x40)
            self.assertEqual(i2c.mem[(0x34, _REG_ADC_EN)], 0x01)
            self.assertEqual(i2c.mem[(0x34, _REG_LDO_ONOFF0)], 0x02 | 0x04 | 0x08)
            self.assertEqual(imu_events, ["resume", "reset"])

            # exit_sleep_hw restores ADCs=0x07, suspends IMU, releases TOUCH_RST=1, keeps DRV off
            b.exit_sleep_hw()
            self.assertEqual(i2c.mem[(0x34, _REG_ADC_EN)], 0x07)
            self.assertEqual(imu_events, ["resume", "reset", "suspend"])
            self.assertEqual((b.io._out >> PIN_TOUCH_RST) & 1, 1)
            self.assertEqual(reset_called, [True, True])
            self.assertFalse(b._drv_enabled)
        finally:
            ultra_mod.Pin = orig_pin

    def test_ble_toggle_state_settings_and_lightsleep_wake(self):
        from app.state import WatchState
        from ui.faces import WatchUI
        import hw.board_twatch_ultra as ultra_mod

        st = WatchState()
        self.assertTrue(st.ble_on)
        self.assertFalse(st.toggle_ble())
        self.assertFalse(st.ble_on)
        self.assertTrue(st.toggle_ble())

        # Verify Ultra 5-tab Settings tap maps (face 3 = CFG, face 4 = PWR)
        ui = WatchUI(types.SimpleNamespace(), st)
        self.assertEqual(ui.num_faces, 5)
        ui.face = 3
        self.assertEqual(ui.handle_settings_tap(200, 120), "toggle_theme")
        self.assertEqual(ui.handle_settings_tap(100, 230), "toggle_haptics")
        self.assertEqual(ui.handle_settings_tap(300, 230), "toggle_chimes")
        self.assertEqual(ui.handle_settings_tap(200, 330), "cycle_brightness")
        ui.face = 4
        self.assertEqual(ui.handle_settings_tap(100, 120), "toggle_ble")
        self.assertEqual(ui.handle_settings_tap(300, 120), "toggle_wrist")
        self.assertEqual(ui.handle_settings_tap(200, 230), "announce")
        self.assertEqual(ui.handle_settings_tap(200, 330), "gps_sync")

        # Render-test all 5 Ultra faces across all 3 decluttered themes (BLE ON & OFF)
        import framebuf
        mock_disp = types.SimpleNamespace(
            width=410, height=502,
            fb=framebuf.FrameBuffer(bytearray(410 * 502 * 2), 410, 502, framebuf.RGB565),
            flush=lambda: None,
        )
        mock_rtc = types.SimpleNamespace(datetime=lambda: (2026, 11, 29, 6, 14, 38, 42))
        ui_full = WatchUI(types.SimpleNamespace(display=mock_disp, rtc=mock_rtc), st)
        st.last_rssi = -94
        st.rx_count = 14
        st.tx_count = 6
        for ble_on in (True, False):
            st.ble_on = ble_on
            for theme in ("classic", "fallout", "oblivion"):
                st.theme = theme
                for face in range(5):
                    ui_full.face = face
                    ui_full.render()

        # Verify configure_lightsleep_wake arms EXT0 (PWR), EXT1 (LoRa DIO1 + IMU), GPIO (BOOT)
        calls = []
        fake_esp32 = types.ModuleType("esp32")
        fake_esp32.WAKEUP_ALL_LOW = 0
        fake_esp32.WAKEUP_ANY_HIGH = 1
        fake_esp32.wake_on_ext0 = lambda pin, level: calls.append(("ext0", pin.pin_id, level))
        fake_esp32.wake_on_ext1 = lambda pins, level: calls.append(("ext1", [p.pin_id for p in pins], level))
        fake_esp32.wake_on_gpio = lambda pins, level: calls.append(("gpio", [p.pin_id for p in pins], level))

        orig_esp32 = sys.modules.get("esp32")
        sys.modules["esp32"] = fake_esp32
        try:
            b = ultra_mod.TWatchUltra()
            b._pmu_irq_pin = _TrackingPin(7, value=1)
            b.boot_btn = _TrackingPin(0, value=1)
            b.imu = types.SimpleNamespace(ready=True, irq=_TrackingPin(8, value=0))
            dio1 = _TrackingPin(14, value=0)

            ok = b.configure_lightsleep_wake(lora_dio1_pin=dio1, wrist_wake=True)
            self.assertTrue(ok)
            self.assertIn(("ext0", 7, 0), calls)
            self.assertIn(("ext1", [14, 8], 1), calls)
            self.assertIn(("gpio", [0], 0), calls)
        finally:
            if orig_esp32 is None:
                sys.modules.pop("esp32", None)
            else:
                sys.modules["esp32"] = orig_esp32

    def test_s3_power_optimizations_and_lightsleep(self):
        import hw.board_twatch_s3 as s3_mod
        import hw.st7789 as st_mod
        import hw.ft6336u as ft_mod
        from hw.axp2101 import AXP2101, _REG_ADC_EN, _REG_LDO_ONOFF0
        from hw.drv2605 import DRV2605, _REG_MODE
        from hw.bma423 import BMA423

        orig_st_spi = st_mod.SPI
        orig_st_pin = st_mod.Pin
        orig_ft_pin = ft_mod.Pin
        _TrackingSPI.instances.clear()
        st_mod.SPI = _TrackingSPI
        st_mod.Pin = _TrackingPin
        ft_mod.Pin = _TrackingPin
        try:
            # ST7789 SPI deinit/reinit on sleep/wake
            disp = st_mod.ST7789()
            spi1 = disp._spi
            disp.sleep()
            self.assertTrue(spi1.deinited)
            self.assertIsNone(disp._spi)
            self.assertIsNone(disp._bl_pwm)
            # Safe no-ops while asleep
            disp.set_brightness(100)
            disp.flush()
            disp.flush_rect(0, 0, 10, 10)
            disp.wake()
            self.assertIsNotNone(disp._spi)
            self.assertIsNotNone(disp._bl_pwm)
            self.assertIsNot(disp._spi, spi1)

            # FT6336U IRQ gating
            i2c = _ExtendedFakeI2C()
            touch = ft_mod.FT6336U(i2c, int_pin=16)
            self.assertIsNone(touch.read_point())
            self.assertEqual(i2c.reads, 0)
            touch._irq.fire_irq()
            touch.read_point()
            self.assertEqual(i2c.reads, 1)

            # TWatchS3 PMU IRQ gating, sleep ADCs, BMA423 suspend/resume, lightsleep wake
            b = s3_mod.TWatchS3()
            b.i2c = i2c
            b.pmu = AXP2101(i2c)
            b.pmu.init_watch_s3()
            b.drv = DRV2605(i2c)
            b._drv_enabled = True
            b.touch = touch
            b.imu = BMA423(i2c, int_pin=None)
            b.imu.ready = True
            b._pmu_irq_pin = _TrackingPin(21, value=1)
            b._pmu_irq_pin.irq(trigger=_TrackingPin.IRQ_FALLING, handler=b._on_pmu_irq)

            reads_before = i2c.reads
            self.assertIsNone(b.poll_button())
            self.assertEqual(i2c.reads, reads_before)

            b.enter_sleep_hw(wrist_wake=True)
            self.assertFalse(b._drv_enabled)
            self.assertEqual(i2c.mem[(0x5A, _REG_MODE)], 0x40)
            self.assertEqual(i2c.mem[(0x34, _REG_ADC_EN)], 0x01)
            # ALDO2 (backlight) and BLDO2 (DRV) OFF; ALDO3 (disp/touch) and ALDO4 (LoRa) ON
            self.assertEqual(i2c.mem[(0x34, _REG_LDO_ONOFF0)], 0x04 | 0x08)

            b.exit_sleep_hw()
            self.assertEqual(i2c.mem[(0x34, _REG_ADC_EN)], 0x07)
            self.assertTrue(b.imu._suspended)
            self.assertEqual(i2c.mem[(0x34, _REG_LDO_ONOFF0)], 0x02 | 0x04 | 0x08)

            calls = []
            fake_esp32 = types.ModuleType("esp32")
            fake_esp32.WAKEUP_ALL_LOW = 0
            fake_esp32.WAKEUP_ANY_HIGH = 1
            fake_esp32.wake_on_ext0 = lambda pin, level: calls.append(("ext0", pin.pin_id, level))
            fake_esp32.wake_on_ext1 = lambda pins, level: calls.append(("ext1", [p.pin_id for p in pins], level))
            orig_esp32 = sys.modules.get("esp32")
            sys.modules["esp32"] = fake_esp32
            try:
                ok = b.configure_lightsleep_wake(lora_dio1_pin=_TrackingPin(9, value=0))
                self.assertTrue(ok)
                self.assertIn(("ext0", 21, 0), calls)
                self.assertIn(("ext1", [9], 1), calls)
            finally:
                if orig_esp32 is None:
                    sys.modules.pop("esp32", None)
                else:
                    sys.modules["esp32"] = orig_esp32
        finally:
            st_mod.SPI = orig_st_spi
            st_mod.Pin = orig_st_pin
            ft_mod.Pin = orig_ft_pin


if __name__ == "__main__":
    unittest.main()
