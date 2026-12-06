"""Unified LilyGO T-Watch-S3 (SX1262) hardware board facade.

Pinout verified against official Xinyuan-LilyGO/LilyGoLib:
  docs/hardware/lilygo-t-watch-s3.md & src/LilyGoWatchS3.cpp
"""

import time
from machine import I2C, Pin, RTC

from .axp2101 import AXP2101
from .pcf85063a import PCF8563
from .drv2605 import DRV2605, FX_STRONG_CLICK, FX_ALERT_BUZZ, FX_SHARP_CLICK
from .st7789 import ST7789
from .ft6336u import FT6336U
from .speaker import Speaker
from .bma423 import BMA423

# Main I2C0 bus (AXP2101, PCF8563, BMA423, DRV2605L)
PIN_I2C_SDA = 10
PIN_I2C_SCL = 11
PIN_PMU_IRQ = 21

# Dedicated Touch I2C1 bus (FT6336U)
PIN_TOUCH_SDA = 39
PIN_TOUCH_SCL = 40
PIN_TOUCH_INT = 16

# Dedicated LoRa SX1262 SPI1 bus
LORA_SPI_BUS = 1
LORA_SCK = 3
LORA_MISO = 4
LORA_MOSI = 1
LORA_CS = 5
LORA_RST = 8
LORA_BUSY = 7
LORA_DIO1 = 9

# Dedicated Display ST7789V3 SPI2 bus
DISP_SPI_BUS = 2
DISP_SCK = 18
DISP_MOSI = 13
DISP_CS = 12
DISP_DC = 38
DISP_BL = 45

# MAX98357A I2S Speaker (always powered off VSYS/DC1, no LDO rail)
SPK_BCLK = 48
SPK_WCLK = 15
SPK_DOUT = 46


class TWatchS3:
    BOARD_NAME = "twatch_s3"
    SCREEN_W = 240
    SCREEN_H = 240
    HAS_GNSS = False
    HAS_BOOT_BTN = False
    QR_TAP_Y_MIN = 180

    def __init__(self):
        self.i2c = None
        self.touch_i2c = None
        self.pmu = None
        self.rtc = None
        self.drv = None
        self.speaker = None
        self.imu = None
        self.display = None
        self.touch = None
        self._pmu_irq_pin = None
        self._pmu_irq_pending = False
        self._wake_cb = None
        self._drv_enabled = False

    def _on_pmu_irq(self, pin):
        self._pmu_irq_pending = True
        cb = self._wake_cb
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def set_wake_callback(self, cb):
        """Register an ISR-safe wakeup callback (e.g. ThreadSafeFlag.set) for PMU button IRQ."""
        self._wake_cb = cb

    def init(self, init_display=True, init_touch=True):
        # 1. Deselect LoRa CS before powering rails
        Pin(LORA_CS, Pin.OUT, value=1)

        # 2. Main I2C0 bus
        self.i2c = I2C(0, scl=Pin(PIN_I2C_SCL), sda=Pin(PIN_I2C_SDA), freq=400_000)
        try:
            print("[S3] I2C0:", [hex(a) for a in self.i2c.scan()])
        except Exception as e:
            print("[S3] I2C0 scan err:", e)

        # 3. AXP2101 PMU: safe 100 mA charge limit (470 mAh battery) + S3 rails
        self.pmu = AXP2101(self.i2c)
        self.pmu.init_watch_s3()
        time.sleep_ms(100)
        try:
            print(
                "[S3] PMU id=0x%02x vbat=%dmV vbus=%dmV pct=%d%% ldo=0x%02x" % (
                    self.pmu.chip_id(),
                    self.pmu.battery_mv(),
                    self.pmu.vbus_mv(),
                    self.pmu.battery_percent(),
                    self.pmu._read8(0x90),
                )
            )
        except Exception as e:
            print("[S3] PMU diag err:", e)

        # 4. Hardware RTC (PCF8563 at reg 0x02) -> sync ESP32 internal RTC if valid
        self.rtc = PCF8563(self.i2c)
        self.sync_system_clock_from_rtc()

        # 5. Haptic driver (DRV2605L, EN on BLDO2), Speaker (MAX98357A), IMU (BMA423)
        # Gate DRV2605L off immediately after probe; powered on-demand only inside buzz()
        try:
            self.drv = DRV2605(self.i2c)
            self.drv.init()
            self.drv.standby()
            self.pmu.set_ldo("BLDO2", 3300, False)
            self._drv_enabled = False
        except OSError:
            self.drv = None
            self.pmu.set_ldo("BLDO2", 3300, False)
            self._drv_enabled = False
        self.speaker = Speaker(
            pmu=None,
            bclk=SPK_BCLK,
            wclk=SPK_WCLK,
            dout=SPK_DOUT,
            ldo_name=None,
        )
        self.imu = BMA423(self.i2c)

        # Hardware IRQ for AXP2101 POK button (GPIO21, active low)
        self._pmu_irq_pin = Pin(PIN_PMU_IRQ, Pin.IN, Pin.PULL_UP)
        try:
            self._pmu_irq_pin.irq(trigger=Pin.IRQ_FALLING, handler=self._on_pmu_irq)
        except Exception:
            pass

        # 6. ST7789V3 240x240 IPS display
        if init_display:
            print("[S3] ST7789 init (bus=%d sck=%d mosi=%d cs=%d dc=%d bl=%d)" % (
                DISP_SPI_BUS, DISP_SCK, DISP_MOSI, DISP_CS, DISP_DC, DISP_BL
            ))
            self.display = ST7789(
                spi_bus=DISP_SPI_BUS,
                sck=DISP_SCK,
                mosi=DISP_MOSI,
                cs=DISP_CS,
                dc=DISP_DC,
                rst=None,
                bl=DISP_BL,
            )
            self.display.init()
            print("[S3] ST7789 init OK")

        # 7. FT6336U capacitive touch on separate I2C1 bus
        if init_touch:
            self.touch_i2c = I2C(1, scl=Pin(PIN_TOUCH_SCL), sda=Pin(PIN_TOUCH_SDA), freq=400_000)
            try:
                print("[S3] I2C1 touch:", [hex(a) for a in self.touch_i2c.scan()])
            except Exception as e:
                print("[S3] I2C1 scan err:", e)
            self.touch = FT6336U(self.touch_i2c, int_pin=PIN_TOUCH_INT)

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
        """Gate off display backlight, haptics, touch monitor, ADCs, and unused IMU while asleep."""
        if self.touch is not None:
            if hasattr(self.touch, "sleep"):
                self.touch.sleep()
            else:
                self.touch.reset_state()

        if self._drv_enabled and self.drv is not None:
            try:
                self.drv.standby()
            except OSError:
                pass
        self._drv_enabled = False

        if self.imu is not None and self.imu.ready:
            if wrist_wake:
                self.imu.resume()
                self.imu.reset_wake_state()
            else:
                self.imu.disable()

        if self.pmu is not None:
            try:
                self.pmu.set_ldo("ALDO2", 3300, False)  # Backlight rail OFF
                self.pmu.set_ldo("BLDO2", 3300, False)  # DRV2605 EN OFF
                self.pmu.set_sleep_adcs(not usb_power)  # 0x00 on battery; keep NTC TS ADC on USB
                self.pmu.clear_irqs()
                self._pmu_irq_pending = False
            except OSError:
                pass

    def exit_sleep_hw(self):
        """Restore backlight LDO, active ADCs, touch, and suspend IMU while screen is awake."""
        if self.pmu is not None:
            try:
                self.pmu.set_sleep_adcs(False)
                self.pmu.set_ldo("ALDO2", 3300, True)
            except OSError:
                pass

        if self.imu is not None and self.imu.ready:
            self.imu.suspend()

        if self.touch is not None:
            if hasattr(self.touch, "wake"):
                self.touch.wake()
            else:
                self.touch.reset_state()

    def configure_lightsleep_wake(self, lora_dio1_pin=None, wrist_wake=False):
        """Configure ESP32-S3 RTC GPIO wakeups for hardware machine.lightsleep().

        Wakes immediately on:
        - PWR button (GPIO21 PMU_IRQ, active LOW via EXT0)
        - LoRa SX1262 RX (GPIO9 DIO1, active HIGH via EXT1)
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
            if lora_dio1_pin is not None and hasattr(esp32, "wake_on_ext1"):
                esp32.wake_on_ext1(pins=(lora_dio1_pin,), level=esp32.WAKEUP_ANY_HIGH)
                ok = True
        except Exception:
            pass

        return ok

    def get_pm_wake_pins(self, lora_dio1_pin=None, wrist_wake=False):
        """Return [(Pin, active_level), ...] for ESP-IDF tickless light-sleep GPIO wakeup."""
        pins = []
        if self._pmu_irq_pin is not None:
            pins.append((self._pmu_irq_pin, 0))
        if lora_dio1_pin is not None:
            pins.append((lora_dio1_pin, 1))
        return pins

    def buzz(self, effect=FX_STRONG_CLICK):
        if self.drv is not None:
            try:
                if not self._drv_enabled and self.pmu is not None:
                    self.pmu.set_ldo("BLDO2", 3300, True)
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
        """Return 'pwr_short', 'pwr_long', or None (IRQ-gated on GPIO21 PMU_IRQ)."""
        if force_pmu or self._pmu_irq_pending or self._pmu_irq_pin is None or self._pmu_irq_pin.value() == 0:
            self._pmu_irq_pending = False
            ev = self.pmu.poll_pwr_button()
            if ev == "short":
                return "pwr_short"
            if ev == "long":
                return "pwr_long"
            if ev in ("vbus_insert", "vbus_remove"):
                return ev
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


WatchBoard = TWatchS3
