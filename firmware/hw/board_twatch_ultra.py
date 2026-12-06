"""Unified LilyGO T-Watch Ultra hardware board facade."""

import time
from machine import I2C, Pin, RTC

from .axp2101 import AXP2101
from .xl9555 import (
    XL9555,
    PIN_DRV_EN,
    PIN_DISP_EN,
    PIN_TOUCH_RST,
    PIN_SD_DETECT,
    PIN_LORA_RF_SW,
)
from .pcf85063a import PCF85063A
from .drv2605 import DRV2605, FX_STRONG_CLICK, FX_ALERT_BUZZ, FX_SHARP_CLICK
from .co5300 import CO5300
from .cst9217 import CST9217
from .speaker import Speaker
from .bhi260 import BHI260AP

# Board GPIO pinout (verified against LilyGoLib lilygo-t-watch-ultra.md & schematic)
PIN_I2C_SDA = 3
PIN_I2C_SCL = 2
PIN_BOOT_BTN = 0
PIN_PMU_IRQ = 7
PIN_TOUCH_INT = 12
PIN_MIC_SCK = 17
PIN_MIC_DAT = 18
PIN_GNSS_PPS = 13

# Shared SPI1 bus (LoRa SX1262 + SD + NFC)
LORA_SPI_BUS = 1
LORA_SCK = 35
LORA_MOSI = 34
LORA_MISO = 33
LORA_CS = 36
LORA_RST = 47
LORA_BUSY = 48
LORA_DIO1 = 14
SD_CS = 21
NFC_CS = 4

# Dedicated Display SPI2 bus (CO5300 1-bit mode over DATA0)
DISP_SPI_BUS = 2
DISP_SCK = 40
DISP_DATA0 = 38
DISP_CS = 41
DISP_RST = 37


class TWatchUltra:
    BOARD_NAME = "twatch_ultra"
    SCREEN_W = 410
    SCREEN_H = 502
    HAS_GNSS = True
    HAS_BOOT_BTN = True
    QR_TAP_Y_MIN = 375

    def __init__(self):
        self.i2c = None
        self.pmu = None
        self.io = None
        self.rtc = None
        self.drv = None
        self.speaker = None
        self.imu = None
        self.display = None
        self.touch = None
        self.boot_btn = None
        self._pmu_irq_pin = None
        self._pmu_irq_pending = False
        self._wake_cb = None
        self._boot_last = 1
        self._boot_down_ms = 0
        self._boot_last_edge_ms = 0
        self._boot_pressed = False
        self._boot_event = None
        self._boot_irq_ok = False
        self._drv_enabled = False

    def _on_pmu_irq(self, pin):
        self._pmu_irq_pending = True
        cb = self._wake_cb
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _on_boot_irq(self, pin):
        v = pin.value()
        now = time.ticks_ms()
        # 40 ms debounce to reject mechanical switch chatter
        if time.ticks_diff(now, self._boot_last_edge_ms) < 40:
            return
        self._boot_last_edge_ms = now
        if v == 0:
            if not self._boot_pressed:
                self._boot_down_ms = now
                self._boot_pressed = True
        elif self._boot_pressed:
            self._boot_pressed = False
            dur = time.ticks_diff(now, self._boot_down_ms)
            self._boot_event = "boot_long" if dur >= 800 else "boot_short"
        cb = self._wake_cb
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def set_wake_callback(self, cb):
        """Register an ISR-safe wakeup callback (e.g. ThreadSafeFlag.set) for buttons & IMU."""
        self._wake_cb = cb
        if self.imu is not None and hasattr(self.imu, "set_wake_callback"):
            self.imu.set_wake_callback(cb)

    def _isolate_unpowered_pins(self):
        """Keep GPIOs to unpowered peripherals high-Z / low so nothing back-feeds rails.

        - NFC_CS (GPIO4): DLDO1 (ST25R3916) is OFF; driving HIGH back-feeds ESD diodes!
        - SD_CS (GPIO21): ALDO1 (SD_VDD) is OFF; driving HIGH leaks 330 uA via R5 10K!
        - MIC_SCK (GPIO17): T3902 mic is on always-on VDD3V3; CLK=0 forces 20 uA sleep!
        - GNSS_PPS (GPIO13): BLDO1 is OFF; keep high-Z.
        """
        for p in (NFC_CS, SD_CS, PIN_MIC_DAT, PIN_GNSS_PPS):
            try:
                Pin(p, Pin.IN)
            except Exception:
                pass
        try:
            Pin(PIN_MIC_SCK, Pin.OUT, value=0)
        except Exception:
            pass

    def init(self, init_display=True, init_touch=True):
        # 1. Deselect powered LoRa CS, and leave unpowered SD/NFC CS high-Z (no rail back-feed!)
        Pin(LORA_CS, Pin.OUT, value=1)
        self._isolate_unpowered_pins()

        # 2. I2C bus
        self.i2c = I2C(0, scl=Pin(PIN_I2C_SCL), sda=Pin(PIN_I2C_SDA), freq=400_000)

        # 3. AXP2101 PMU: safe 400 mA charge limit, disable unused DCDC2..5, Display + LoRa only
        self.pmu = AXP2101(self.i2c)
        self.pmu.init_watch()
        time.sleep_ms(30)

        # 4. XL9555 IO Expander: enable display VCI, select built-in LoRa ant, reset touch
        self.io = XL9555(self.i2c)
        self.io.set_output(PIN_DISP_EN, 1)
        self.io.set_output(PIN_DRV_EN, 1)
        self.io.set_output(PIN_TOUCH_RST, 0)
        self.io.set_input(PIN_SD_DETECT)
        self.io.set_output(PIN_LORA_RF_SW, 1)  # 1 = built-in LoRa antenna (SKY13453)
        time.sleep_ms(15)
        self.io.write(PIN_TOUCH_RST, 1)
        time.sleep_ms(60)

        # 5. Hardware RTC (PCF85063A) -> sync ESP32 internal RTC if valid
        self.rtc = PCF85063A(self.i2c)
        self.sync_system_clock_from_rtc()

        # 6. Haptic driver (DRV2605) & Speaker (MAX98357A) & IMU (BHI260AP)
        # Gate DRV2605 off immediately after probe; powered on-demand only inside buzz()
        try:
            self.drv = DRV2605(self.i2c)
            self.drv.init()
            self.drv.standby()
            self.io.write(PIN_DRV_EN, 0)
            self._drv_enabled = False
        except OSError:
            self.drv = None
            self.io.write(PIN_DRV_EN, 0)
            self._drv_enabled = False
        self.speaker = Speaker(self.pmu)
        self.imu = BHI260AP(self.i2c, self.pmu)

        # 7. Hardware IRQs for AXP2101 POK (GPIO7, active low) & BOOT button (GPIO0, active low)
        self._pmu_irq_pin = Pin(PIN_PMU_IRQ, Pin.IN, Pin.PULL_UP)
        try:
            self._pmu_irq_pin.irq(trigger=Pin.IRQ_FALLING, handler=self._on_pmu_irq)
        except Exception:
            pass
        self.boot_btn = Pin(PIN_BOOT_BTN, Pin.IN, Pin.PULL_UP)
        self._boot_last = self.boot_btn.value()
        try:
            self.boot_btn.irq(trigger=Pin.IRQ_FALLING | Pin.IRQ_RISING, handler=self._on_boot_irq)
            self._boot_irq_ok = True
        except Exception:
            self._boot_irq_ok = False

        # 8. CO5300 AMOLED display
        if init_display:
            self.display = CO5300(
                spi_bus=DISP_SPI_BUS,
                sck=DISP_SCK,
                mosi=DISP_DATA0,
                cs=DISP_CS,
                rst=DISP_RST,
            )
            self.display.init()

        # 9. CST9217 capacitive touch
        if init_touch:
            self.touch = CST9217(self.i2c, int_pin=PIN_TOUCH_INT)

    def sync_system_clock_from_rtc(self):
        try:
            yr, mo, dy, wd, hr, mn, sc = self.rtc.datetime()
            if 2024 <= yr <= 2099:
                RTC().datetime((yr, mo, dy, wd, hr, mn, sc, 0))
        except Exception:
            pass

    def set_datetime(self, yr, mo, dy, wd, hr, mn, sc):
        self.rtc.datetime((yr, mo, dy, wd, hr, mn, sc))
        RTC().datetime((yr, mo, dy, wd, hr, mn, sc, 0))

    def enter_sleep_hw(self, wrist_wake=False, gnss_active=False, usb_power=False):
        """Put all non-essential T-Watch Ultra peripherals into deep sleep / powered off."""
        # 1. Put CST9217 touch into true I2C deep sleep (~3.4 uA per LilyGoLib);
        #    keep ALDO2 ON (avoids +600 uA back-feed) and leave TP_RST HIGH (no pull-up drain).
        if self.touch is not None:
            if hasattr(self.touch, "sleep"):
                self.touch.sleep()
            else:
                self.touch.reset_state()

        # 2. Gate off DRV2605 haptic driver (standby + EN=0 -> 0 uA) & cut AMOLED VCI boost!
        if self._drv_enabled and self.drv is not None:
            try:
                self.drv.standby()
            except OSError:
                pass
        if self.io is not None:
            try:
                self.io.write(PIN_DRV_EN, 0)
                self.io.write(PIN_DISP_EN, 0)  # Cut AMOLED VCI/ELVDD/ELVSS boost (LilyGo sleepDisplay)
            except OSError:
                pass
        self._drv_enabled = False

        # 3. Resume BHI260AP hardware wrist-tilt only if wrist-raise wake is enabled
        keep_imu = False
        if wrist_wake and self.imu is not None and self.imu.ready:
            self.imu.resume()
            self.imu.reset_wake_state()
            keep_imu = True
        elif not wrist_wake and self.imu is not None and self.imu.ready:
            # ALDO4 is about to be cut; mark firmware unloaded so ready stays accurate
            self.imu.disable()

        # 4. Keep unpowered peripheral GPIOs isolated (NFC_CS, SD_CS high-Z; MIC_SCK low)
        self._isolate_unpowered_pins()

        # 5. On battery: disable all AXP2101 ADCs (0x00). On USB: keep TS/VBAT/VBUS ADCs (0x07)
        #    for NTC thermal safety while charging. Always cut unused rails & clear IRQs.
        if self.pmu is not None:
            try:
                self.pmu.set_sleep_adcs(not usb_power)
                self.pmu.ensure_ultra_sleep_rails(keep_imu=keep_imu, keep_gnss=gnss_active)
                self.pmu.clear_irqs()
                self._pmu_irq_pending = False
            except OSError:
                pass

    def exit_sleep_hw(self):
        """Restore active ADCs, AMOLED VCI boost, CST9217 touch reset pulse, and suspend IMU."""
        if self.pmu is not None:
            try:
                self.pmu.set_sleep_adcs(False)
            except OSError:
                pass

        # Suspend BHI260AP while screen is awake (~20 uA, keeps RAM firmware loaded)
        if self.imu is not None and self.imu.ready:
            self.imu.suspend()

        # Restore AMOLED VCI boost & wake CST9217 from I2C deep sleep via TP_RST (bit 8) pulse
        if self.io is not None:
            try:
                self.io.write(PIN_DISP_EN, 1)
                self.io.write(PIN_TOUCH_RST, 0)
                time.sleep_ms(15)
                self.io.write(PIN_TOUCH_RST, 1)
            except OSError:
                pass
        if self.touch is not None:
            self.touch.reset_state()

        # Re-arm BOOT edge IRQ (esp32.wake_on_gpio switches GPIO0 to LOW_LEVEL during lightsleep)
        if self.boot_btn is not None and self._boot_irq_ok:
            try:
                self.boot_btn.irq(trigger=Pin.IRQ_FALLING | Pin.IRQ_RISING, handler=self._on_boot_irq)
            except Exception:
                pass

    def configure_lightsleep_wake(self, lora_dio1_pin=None, wrist_wake=False):
        """Configure ESP32-S3 RTC GPIO wakeup sources for hardware machine.lightsleep().

        Wakes immediately on:
        - PWR button (GPIO7 PMU_IRQ, active LOW via EXT0)
        - LoRa SX1262 RX (GPIO14 DIO1, active HIGH via EXT1)
        - BHI260AP IMU FIFO (GPIO8 INT, active HIGH via EXT1 when wrist_wake=True)
        - BOOT button (GPIO0, active LOW via wake_on_gpio if supported)
        """
        try:
            import esp32
        except ImportError:
            return False

        ok = False
        try:
            if self._pmu_irq_pin is not None and hasattr(esp32, "wake_on_ext0"):
                esp32.wake_on_ext0(pin=self._pmu_irq_pin, level=esp32.WAKEUP_ALL_LOW)
                ok = True
        except Exception:
            pass

        try:
            high_pins = []
            if lora_dio1_pin is not None:
                high_pins.append(lora_dio1_pin)
            if wrist_wake and self.imu is not None and self.imu.ready:
                high_pins.append(self.imu.irq)
            if high_pins and hasattr(esp32, "wake_on_ext1"):
                esp32.wake_on_ext1(pins=tuple(high_pins), level=esp32.WAKEUP_ANY_HIGH)
                ok = True
        except Exception:
            pass

        try:
            if self.boot_btn is not None and hasattr(esp32, "wake_on_gpio"):
                esp32.wake_on_gpio((self.boot_btn,), esp32.WAKEUP_ALL_LOW)
        except Exception:
            pass

        return ok

    def get_pm_wake_pins(self, lora_dio1_pin=None, wrist_wake=False):
        """Return [(Pin, active_level), ...] for ESP-IDF tickless light-sleep GPIO wakeup."""
        pins = []
        if self._pmu_irq_pin is not None:
            pins.append((self._pmu_irq_pin, 0))
        if self.boot_btn is not None:
            pins.append((self.boot_btn, 0))
        if lora_dio1_pin is not None:
            pins.append((lora_dio1_pin, 1))
        if wrist_wake and self.imu is not None and self.imu.ready and self.imu.irq is not None:
            pins.append((self.imu.irq, 1))
        return pins

    def buzz(self, effect=FX_STRONG_CLICK):
        if self.drv is not None:
            try:
                if not self._drv_enabled and self.io is not None:
                    self.io.write(PIN_DRV_EN, 1)
                    time.sleep_ms(2)
                    self.drv.init()
                    self._drv_enabled = True
                self.drv.play(effect)
            except OSError:
                pass

    def buzz_alert(self):
        self.buzz(FX_ALERT_BUZZ)

    def buzz_click(self):
        self.buzz(FX_SHARP_CLICK)

    def poll_button(self, force_pmu=False):
        """Return 'pwr_short', 'pwr_long', 'boot_short', 'boot_long', or None.

        Gates AXP2101 I2C reads on PMU_IRQ (GPIO7) when idle, with optional force_pmu
        safety check, and returns ISR-latched BOOT press/release events immediately.
        """
        if self._boot_event is not None:
            ev = self._boot_event
            self._boot_event = None
            self._boot_last = self.boot_btn.value()
            return ev

        if force_pmu or self._pmu_irq_pending or self._pmu_irq_pin is None or self._pmu_irq_pin.value() == 0:
            self._pmu_irq_pending = False
            ev = self.pmu.poll_pwr_button()
            if ev == "short":
                return "pwr_short"
            if ev == "long":
                return "pwr_long"
            if ev in ("vbus_insert", "vbus_remove"):
                return ev

        # Only run polling fallback if hardware BOOT IRQ is unavailable
        if not self._boot_irq_ok:
            val = self.boot_btn.value()
            now = time.ticks_ms()
            if self._boot_last == 1 and val == 0:
                self._boot_down_ms = now
                self._boot_pressed = True
            elif self._boot_last == 0 and val == 1:
                self._boot_pressed = False
                dur = time.ticks_diff(now, self._boot_down_ms)
                self._boot_last = val
                return "boot_long" if dur >= 800 else "boot_short"
            self._boot_last = val
        return None

    def lora_board_config(self):
        """Return LoRaInterface pinout dict for uP-reticulum."""
        return {
            "spi_bus": LORA_SPI_BUS,
            "sck_pin": LORA_SCK,
            "mosi_pin": LORA_MOSI,
            "miso_pin": LORA_MISO,
            "cs_pin": LORA_CS,
            "busy_pin": LORA_BUSY,
            "dio1_pin": LORA_DIO1,
            "reset_pin": LORA_RST,
            "dio2_rf_sw": True,
            "dio3_tcxo_millivolts": 1800,
            "use_dcdc": True,
            "spi_baudrate": 8_000_000,
        }


WatchBoard = TWatchUltra
