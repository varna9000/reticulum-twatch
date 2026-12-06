"""X-Powers AXP2101 PMU driver for LilyGO T-Watch Ultra (I2C 0x34)."""

from micropython import const
import time

AXP2101_ADDR = const(0x34)

_REG_STATUS1       = const(0x00)
_REG_STATUS2       = const(0x01)
_REG_CHIP_ID       = const(0x03)
_REG_COMMON_CFG    = const(0x10)
_REG_RESET_GAUGE   = const(0x17)
_REG_CHG_GAUGE_EN  = const(0x18)
_REG_ADC_EN        = const(0x30)
_REG_VBAT_H        = const(0x34)
_REG_VBUS_H        = const(0x38)
_REG_IRQ_EN0       = const(0x40)
_REG_IRQ_EN1       = const(0x41)
_REG_IRQ_EN2       = const(0x42)
_REG_IRQ_STAT0     = const(0x48)
_REG_IRQ_STAT1     = const(0x49)
_REG_IRQ_STAT2     = const(0x4A)
_REG_ICC_CHG       = const(0x62)
_REG_ITERM_CHG     = const(0x63)
_REG_CV_CHG_VOL    = const(0x64)
_REG_CHGLED        = const(0x69)
_REG_BTN_BAT_VOL   = const(0x6A)
_REG_DCDC_ONOFF    = const(0x80)
_REG_LDO_ONOFF0    = const(0x90)
_REG_LDO_ONOFF1    = const(0x91)
_REG_ALDO1_VOL     = const(0x92)
_REG_ALDO2_VOL     = const(0x93)
_REG_ALDO3_VOL     = const(0x94)
_REG_ALDO4_VOL     = const(0x95)
_REG_BLDO1_VOL     = const(0x96)
_REG_BLDO2_VOL     = const(0x97)
_REG_DLDO1_VOL     = const(0x99)
_REG_BAT_PARAMS    = const(0xA1)
_REG_GAUGE_CTRL    = const(0xA2)
_REG_BAT_PERCENT   = const(0xA4)

# Official 128-byte fuel gauge OCV/capacity table for T-Watch Ultra 1100 mAh cell (LilyGoWatchUltra.cpp)
ULTRA_BATTER_PARAMS = bytes((
    0x01, 0xF5, 0x40, 0x00, 0x1B, 0x1E, 0x28, 0x0F, 0x0C, 0x1E, 0x32, 0x02, 0x14, 0x05, 0x0A, 0x04,
    0x74, 0xFC, 0xF4, 0x0D, 0x43, 0x10, 0x52, 0xFB, 0xA6, 0x01, 0xEA, 0x04, 0x64, 0x06, 0x52, 0x06,
    0x18, 0x0A, 0xE7, 0x0F, 0x9F, 0x0F, 0x51, 0x09, 0xF7, 0x0E, 0x89, 0x0E, 0x71, 0x04, 0x58, 0x04,
    0x43, 0x09, 0x32, 0x0E, 0x1C, 0x0E, 0x14, 0x09, 0x04, 0x0D, 0xE9, 0x0D, 0xDE, 0x03, 0xC8, 0x03,
    0xB3, 0x08, 0x9D, 0x0D, 0x79, 0x0D, 0x3A, 0x07, 0xF5, 0x9E, 0x56, 0x47, 0x36, 0x20, 0x24, 0x17,
    0xC5, 0x98, 0x7E, 0x66, 0x4E, 0x44, 0x38, 0x1A, 0x12, 0x0A, 0xF6, 0x00, 0x00, 0xF6, 0x00, 0xF6,
    0x00, 0xFB, 0x00, 0x00, 0xFB, 0x00, 0x00, 0xFB, 0x00, 0x00, 0xF6, 0x00, 0x00, 0xF6, 0x00, 0xF6,
    0x00, 0xFB, 0x00, 0x00, 0xFB, 0x00, 0x00, 0xFB, 0x00, 0x00, 0xF6, 0x00, 0x00, 0xF6, 0x00, 0xF6,
))

# LDO channel bitmasks in _REG_LDO_ONOFF0 and voltage register offsets
LDO_MAP = {
    "ALDO1": (0x01, _REG_ALDO1_VOL),  # SD Card
    "ALDO2": (0x02, _REG_ALDO2_VOL),  # Display
    "ALDO3": (0x04, _REG_ALDO3_VOL),  # LoRa
    "ALDO4": (0x08, _REG_ALDO4_VOL),  # BHI260AP Sensor
    "BLDO1": (0x10, _REG_BLDO1_VOL),  # GNSS
    "BLDO2": (0x20, _REG_BLDO2_VOL),  # Speaker
    "DLDO1": (0x80, _REG_DLDO1_VOL),  # NFC
}

# IRQ1 bits for power key (POK) and USB VBUS plug/unplug
IRQ1_POK_LONG    = const(0x04)
IRQ1_POK_SHORT   = const(0x08)
IRQ1_VBUS_REMOVE = const(0x40)
IRQ1_VBUS_INSERT = const(0x80)


class AXP2101:
    def __init__(self, i2c, addr=AXP2101_ADDR):
        self.i2c = i2c
        self.addr = addr
        self._buf1 = bytearray(1)
        self._buf2 = bytearray(2)

    def _read8(self, reg):
        self.i2c.readfrom_mem_into(self.addr, reg, self._buf1)
        return self._buf1[0]

    def _write8(self, reg, val):
        self._buf1[0] = val & 0xFF
        self.i2c.writeto_mem(self.addr, reg, self._buf1)

    def _read16(self, reg):
        self.i2c.readfrom_mem_into(self.addr, reg, self._buf2)
        return (self._buf2[0] << 8) | self._buf2[1]

    def chip_id(self):
        return self._read8(_REG_CHIP_ID)

    def calibrate_gauge(self, params=ULTRA_BATTER_PARAMS):
        """Load 128-byte battery fuel-gauge profile once (skipped if already loaded)."""
        if len(params) != 128:
            return False
        ctrl = self._read8(_REG_GAUGE_CTRL)
        if ctrl & 0x10:
            return True  # Custom ROM table already enabled
        # Reset gauge (10 ms pulse for 32 kHz E-Gauge logic), enter param-write mode, stream 128 bytes
        rg = self._read8(_REG_RESET_GAUGE)
        self._write8(_REG_RESET_GAUGE, rg | 0x04)
        time.sleep_ms(10)
        self._write8(_REG_RESET_GAUGE, rg & ~0x04)
        self._write8(_REG_GAUGE_CTRL, ctrl & ~0x01)
        self._write8(_REG_GAUGE_CTRL, (ctrl & ~0x01) | 0x01)
        for b in params:
            self._write8(_REG_BAT_PARAMS, b)
        # Exit param-write mode, select SRAM curve (bit 4 = 1), and reset gauge to apply
        self._write8(_REG_GAUGE_CTRL, ctrl & ~0x01)
        self._write8(_REG_GAUGE_CTRL, (ctrl & ~0x01) | 0x10)
        self._write8(_REG_RESET_GAUGE, rg | 0x04)
        time.sleep_ms(10)
        self._write8(_REG_RESET_GAUGE, rg & ~0x04)
        return True

    def init_watch(self):
        """Configure AXP2101 for T-Watch Ultra: safe charge rate, minimal ADCs/rails."""
        # Disable unused buck converters (DCDC2..5) — factory OTP leaves DCDC4 & DCDC5 ON!
        # Keep ONLY DCDC1 (bit 0 = ESP32-S3 3.3V) enabled.
        self._write8(_REG_DCDC_ONOFF, 0x01)
        # Disable unused DLDO2
        self._write8(_REG_LDO_ONOFF1, 0x00)
        # Disable CHGLED (manual HiZ per LilyGoWatchUltra.cpp)
        self._write8(_REG_CHGLED, 0x00)

        # Enable only battery voltage, TS, and VBUS ADCs (0x07); keep VSYS/DieTemp/GPADC off
        self._write8(_REG_ADC_EN, 0x07)
        # Enable cell charger (bit 1) + button RTC battery charger (bit 2) + fuel gauge (bit 3);
        # explicitly CLEAR bit 0 (AXP2101 watchdog timer — must NOT be enabled!).
        val = self._read8(_REG_CHG_GAUGE_EN)
        self._write8(_REG_CHG_GAUGE_EN, (val & ~0x01) | 0x0E)
        # Set button backup battery charge voltage to 3.3V (0x07, per LilyGoWatchUltra.cpp)
        self._write8(_REG_BTN_BAT_VOL, 0x07)
        # Cap constant-current charge at 400 mA (0x0A) - LilyGO warns < 500 mA
        self._write8(_REG_ICC_CHG, 0x0A)
        # 4.2V CV charge voltage (0x03) and 50 mA termination (0x12) for full 100% top-off
        self._write8(_REG_CV_CHG_VOL, 0x03)
        self._write8(_REG_ITERM_CHG, 0x12)
        # Calibrate fuel gauge for the 1100 mAh T-Watch Ultra LiPo (idempotent)
        try:
            self.calibrate_gauge(ULTRA_BATTER_PARAMS)
        except OSError:
            pass
        # Enable POK short/long press + USB VBUS insert/remove IRQs on IRQ1
        self._write8(_REG_IRQ_EN0, 0x00)
        self._write8(_REG_IRQ_EN1, IRQ1_POK_SHORT | IRQ1_POK_LONG | IRQ1_VBUS_INSERT | IRQ1_VBUS_REMOVE)
        self._write8(_REG_IRQ_EN2, 0x00)
        self.clear_irqs()

        # Configure power rails: only Display (ALDO2) + LoRa (ALDO3) ON by default
        # Note: per LilyGoLib, keep ALDO2 enabled during sleep (cutting it causes +600 uA back-feed)
        # Note: ALDO4 is VDD1V8 (1.8V!) for BHI260AP + RS0104 level shifter per schematic!
        self.set_ldo("ALDO2", 3300, True)   # Display/Touch 3.3V logic
        self.set_ldo("ALDO3", 3300, True)   # LoRa SX1262
        self.set_ldo("ALDO1", 3300, False)  # SD Card OFF
        self.set_ldo("ALDO4", 1800, False)  # BHI260AP 1.8V OFF
        self.set_ldo("BLDO1", 3300, False)  # GNSS OFF
        self.set_ldo("BLDO2", 3300, False)  # Speaker OFF
        self.set_ldo("DLDO1", 3300, False)  # NFC OFF
        # Ensure CPUSLDO (bit 6) is also cleared
        self._write8(_REG_LDO_ONOFF0, 0x02 | 0x04)

    def set_sleep_adcs(self, asleep):
        """Gate TS/VBUS ADCs off on battery sleep (0x01 keeps VBAT ADC on so E-Gauge tracks SoC)."""
        self._write8(_REG_ADC_EN, 0x01 if asleep else 0x07)

    def ensure_ultra_sleep_rails(self, keep_imu=False, keep_gnss=False):
        """Force all unused T-Watch Ultra DCDC/LDO rails OFF.

        Keeps DCDC1 (ESP32-S3), ALDO2 (Display logic - avoids +600 uA back-feed),
        and ALDO3 (LoRa) ON; cuts DCDC2..5, CPUSLDO, DLDO1/2, ALDO1, BLDO2.
        """
        mask = 0x02 | 0x04  # ALDO2 (Display) + ALDO3 (LoRa)
        if keep_imu:
            mask |= 0x08    # ALDO4 (BHI260AP 1.8V)
        if keep_gnss:
            mask |= 0x10    # BLDO1 (GNSS)
        self._write8(_REG_DCDC_ONOFF, 0x01)
        self._write8(_REG_LDO_ONOFF1, 0x00)
        self._write8(_REG_LDO_ONOFF0, mask)

    def init_watch_s3(self):
        """Configure AXP2101 for T-Watch-S3: 100 mA charge cap (470 mAh cell) + S3 rails."""
        # Disable unused buck converters (DCDC2..5) and DLDO2; keep ONLY DCDC1 (ESP32-S3)
        self._write8(_REG_DCDC_ONOFF, 0x01)
        self._write8(_REG_LDO_ONOFF1, 0x00)
        self._write8(_REG_CHGLED, 0x00)

        # Enable only battery voltage, TS, and VBUS ADCs (0x07); keep VSYS/DieTemp/GPADC off
        self._write8(_REG_ADC_EN, 0x07)
        # Enable cell charger (bit 1) + button RTC battery charger (bit 2) + fuel gauge (bit 3);
        # explicitly CLEAR bit 0 (AXP2101 watchdog timer — must NOT be enabled!).
        val = self._read8(_REG_CHG_GAUGE_EN)
        self._write8(_REG_CHG_GAUGE_EN, (val & ~0x01) | 0x0E)
        self._write8(_REG_BTN_BAT_VOL, 0x07)
        # CRITICAL: T-Watch-S3 has a 470 mAh battery; LilyGO warns charge current < 130 mA.
        # 0x04 = 100 mA constant-current charge limit, 25 mA termination (0x11), 4.2V CV (0x03).
        self._write8(_REG_ICC_CHG, 0x04)
        self._write8(_REG_CV_CHG_VOL, 0x03)
        self._write8(_REG_ITERM_CHG, 0x11)
        # Enable POK short/long press + USB VBUS insert/remove IRQs on IRQ1
        self._write8(_REG_IRQ_EN0, 0x00)
        self._write8(_REG_IRQ_EN1, IRQ1_POK_SHORT | IRQ1_POK_LONG | IRQ1_VBUS_INSERT | IRQ1_VBUS_REMOVE)
        self._write8(_REG_IRQ_EN2, 0x00)
        self.clear_irqs()

        # T-Watch-S3 rails (per LilyGoLib LilyGoWatchS3.cpp):
        # ALDO2 = Display Backlight, ALDO3 = Display & Touch, ALDO4 = LoRa SX1262,
        # BLDO2 = DRV2605 Haptic Enable
        self.set_ldo("ALDO2", 3300, True)   # Backlight
        self.set_ldo("ALDO3", 3300, True)   # Display & Touch
        self.set_ldo("ALDO4", 3300, True)   # LoRa SX1262
        self.set_ldo("BLDO2", 3300, True)   # DRV2605 Haptic Enable
        self.set_ldo("ALDO1", 3300, False)  # Unused
        self.set_ldo("BLDO1", 3300, False)  # Unused
        self.set_ldo("DLDO1", 3300, False)  # Unused
        # Ensure CPUSLDO (bit 6) is cleared
        self._write8(_REG_LDO_ONOFF0, 0x02 | 0x04 | 0x08 | 0x20)

    def set_ldo(self, name, mv=3300, enable=True):
        bit, vreg = LDO_MAP[name]
        if mv is not None:
            # 500 mV .. 3500 mV in 100 mV steps
            step = max(0, min(30, (mv - 500) // 100))
            self._write8(vreg, step)
        ctrl = self._read8(_REG_LDO_ONOFF0)
        if enable:
            ctrl |= bit
        else:
            ctrl &= ~bit
        self._write8(_REG_LDO_ONOFF0, ctrl)

    def battery_mv(self):
        raw = self._read16(_REG_VBAT_H)
        return ((raw >> 8) & 0x1F) << 8 | (raw & 0xFF)

    def vbus_mv(self):
        raw = self._read16(_REG_VBUS_H)
        return ((raw >> 8) & 0x1F) << 8 | (raw & 0xFF)

    def battery_percent(self):
        pct = self._read8(_REG_BAT_PERCENT)
        return min(100, pct)

    def is_vbus_in(self):
        return bool(self._read8(_REG_STATUS1) & 0x20)

    def is_charging(self):
        return ((self._read8(_REG_STATUS2) >> 5) & 0x03) == 0x01

    def poll_pwr_button(self):
        """Return 'short', 'long', or None, and clear ALL pending IRQs so PMU_IRQ releases high."""
        s1 = self._read8(_REG_IRQ_STAT1)
        if s1:
            self._write8(_REG_IRQ_STAT1, s1)
        # Always clear any stray IRQ0/IRQ2 flags even when s1 matched, so open-drain PMU_IRQ
        # (GPIO7) can never stay stuck LOW and prevent ESP32 EXT0 lightsleep.
        s0 = self._read8(_REG_IRQ_STAT0)
        if s0:
            self._write8(_REG_IRQ_STAT0, s0)
        s2 = self._read8(_REG_IRQ_STAT2)
        if s2:
            self._write8(_REG_IRQ_STAT2, s2)
        if s1 & IRQ1_POK_LONG:
            return "long"
        if s1 & IRQ1_POK_SHORT:
            return "short"
        if s1 & IRQ1_VBUS_INSERT:
            return "vbus_insert"
        if s1 & IRQ1_VBUS_REMOVE:
            return "vbus_remove"
        return None

    def clear_irqs(self):
        self._write8(_REG_IRQ_STAT0, 0xFF)
        self._write8(_REG_IRQ_STAT1, 0xFF)
        self._write8(_REG_IRQ_STAT2, 0xFF)

    def power_off(self):
        val = self._read8(_REG_COMMON_CFG)
        self._write8(_REG_COMMON_CFG, val | 0x01)
