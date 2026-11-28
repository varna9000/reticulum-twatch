"""Unified LilyGO T-Watch Ultra hardware board facade."""

import time
from machine import I2C, Pin, RTC

from .axp2101 import AXP2101
from .xl9555 import XL9555, PIN_DRV_EN, PIN_DISP_EN, PIN_TOUCH_RST, PIN_SD_DETECT
from .pcf85063a import PCF85063A
from .drv2605 import DRV2605, FX_STRONG_CLICK, FX_ALERT_BUZZ, FX_SHARP_CLICK
from .co5300 import CO5300
from .cst9217 import CST9217
from .speaker import Speaker
from .bhi260 import BHI260AP

# Board GPIO pinout (verified against LilyGoLib lilygo-t-watch-ultra.md)
PIN_I2C_SDA = 3
PIN_I2C_SCL = 2
PIN_BOOT_BTN = 0
PIN_PMU_IRQ = 7
PIN_TOUCH_INT = 12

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
        self._boot_last = 1
        self._boot_down_ms = 0
        self._drv_enabled = False

    def init(self, init_display=True, init_touch=True):
        # 1. Deselect all devices on shared SPI1 bus before powering rails
        for cs_pin in (LORA_CS, SD_CS, NFC_CS):
            Pin(cs_pin, Pin.OUT, value=1)

        # 2. I2C bus
        self.i2c = I2C(0, scl=Pin(PIN_I2C_SCL), sda=Pin(PIN_I2C_SDA), freq=400_000)

        # 3. AXP2101 PMU: safe 400 mA charge limit, enable Display + LoRa rails only
        self.pmu = AXP2101(self.i2c)
        self.pmu.init_watch()
        time.sleep_ms(30)

        # 4. XL9555 IO Expander: enable display power, haptic enable, reset touch
        self.io = XL9555(self.i2c)
        self.io.set_output(PIN_DISP_EN, 1)
        self.io.set_output(PIN_DRV_EN, 1)
        self.io.set_output(PIN_TOUCH_RST, 0)
        self.io.set_input(PIN_SD_DETECT)
        time.sleep_ms(15)
        self.io.write(PIN_TOUCH_RST, 1)
        time.sleep_ms(60)

        # 5. Hardware RTC (PCF85063A) -> sync ESP32 internal RTC if valid
        self.rtc = PCF85063A(self.i2c)
        self.sync_system_clock_from_rtc()

        # 6. Haptic driver (DRV2605) & Speaker (MAX98357A) & IMU (BHI260AP)
        try:
            self.drv = DRV2605(self.i2c)
            self.drv.init()
            self._drv_enabled = True
        except OSError:
            self.drv = None
        self.speaker = Speaker(self.pmu)
        self.imu = BHI260AP(self.i2c, self.pmu)

        # 7. BOOT button (GPIO0, active low)
        self.boot_btn = Pin(PIN_BOOT_BTN, Pin.IN, Pin.PULL_UP)
        self._boot_last = self.boot_btn.value()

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

    def enter_sleep_hw(self):
        """Gate off touch panel and haptic driver while AMOLED is asleep (~3 mA saved)."""
        if self.io is not None:
            try:
                # Hold CST9217 touch in reset & disable DRV2605 haptic EN
                self.io.write(PIN_TOUCH_RST, 0)
                self.io.write(PIN_DRV_EN, 0)
                self._drv_enabled = False
            except OSError:
                pass

    def exit_sleep_hw(self):
        """Restore touch panel and haptic driver on screen wake."""
        if self.io is not None:
            try:
                self.io.write(PIN_DRV_EN, 1)
                self.io.write(PIN_TOUCH_RST, 1)
                time.sleep_ms(35)
                if self.drv is not None:
                    self.drv.init()
                self._drv_enabled = True
            except OSError:
                pass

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

    def poll_button(self):
        """Return 'pwr_short', 'pwr_long', 'boot_short', 'boot_long', or None."""
        ev = self.pmu.poll_pwr_button()
        if ev == "short":
            return "pwr_short"
        if ev == "long":
            return "pwr_long"

        val = self.boot_btn.value()
        now = time.ticks_ms()
        if self._boot_last == 1 and val == 0:
            self._boot_down_ms = now
        elif self._boot_last == 0 and val == 1:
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
