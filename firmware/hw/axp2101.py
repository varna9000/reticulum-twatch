"""X-Powers AXP2101 PMU driver for LilyGO T-Watch Ultra (I2C 0x34)."""

from micropython import const

AXP2101_ADDR = const(0x34)

_REG_STATUS1       = const(0x00)
_REG_STATUS2       = const(0x01)
_REG_CHIP_ID       = const(0x03)
_REG_COMMON_CFG    = const(0x10)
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
_REG_LDO_ONOFF0    = const(0x90)
_REG_ALDO1_VOL     = const(0x92)
_REG_ALDO2_VOL     = const(0x93)
_REG_ALDO3_VOL     = const(0x94)
_REG_ALDO4_VOL     = const(0x95)
_REG_BLDO1_VOL     = const(0x96)
_REG_BLDO2_VOL     = const(0x97)
_REG_DLDO1_VOL     = const(0x99)
_REG_BAT_PERCENT   = const(0xA4)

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

# IRQ1 bits for power key (POK)
IRQ1_POK_SHORT = const(0x08)
IRQ1_POK_LONG  = const(0x04)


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

    def init_watch(self):
        """Configure AXP2101 for T-Watch Ultra: safe charge rate, minimal ADCs/rails."""
        # Enable only battery voltage, TS, and VBUS ADCs (0x07); keep VSYS/DieTemp/GPADC off
        self._write8(_REG_ADC_EN, 0x07)
        # Enable cell charger + fuel gauge + button battery charger
        val = self._read8(_REG_CHG_GAUGE_EN)
        self._write8(_REG_CHG_GAUGE_EN, val | 0x0B)
        # Cap constant-current charge at 400 mA (0x0A) - LilyGO warns < 500 mA
        self._write8(_REG_ICC_CHG, 0x0A)
        # Enable POK short/long press IRQs on IRQ1, disable noisy ones
        self._write8(_REG_IRQ_EN0, 0x00)
        self._write8(_REG_IRQ_EN1, IRQ1_POK_SHORT | IRQ1_POK_LONG)
        self._write8(_REG_IRQ_EN2, 0x00)
        self.clear_irqs()

        # Configure power rails: only Display (ALDO2) + LoRa (ALDO3) ON by default
        # Note: per LilyGoLib, keep ALDO2 enabled during sleep (cutting it causes +600 uA back-feed)
        self.set_ldo("ALDO2", 3300, True)   # Display
        self.set_ldo("ALDO3", 3300, True)   # LoRa SX1262
        self.set_ldo("ALDO1", 3300, False)  # SD Card OFF
        self.set_ldo("ALDO4", 3300, False)  # BHI260AP OFF
        self.set_ldo("BLDO1", 3300, False)  # GNSS OFF
        self.set_ldo("BLDO2", 3300, False)  # Speaker OFF
        self.set_ldo("DLDO1", 3300, False)  # NFC OFF

    def set_sleep_adcs(self, asleep):
        """Minimize AXP2101 ADC power while sleeping (VBAT-only 0x01 vs active 0x07)."""
        self._write8(_REG_ADC_EN, 0x01 if asleep else 0x07)

    def ensure_ultra_sleep_rails(self, keep_imu=False, keep_gnss=False):
        """Force all unused T-Watch Ultra LDO rails OFF in a single I2C write.

        Keeps ALDO2 (Display - avoids +600 uA back-feed per LilyGoLib) and ALDO3 (LoRa) ON.
        """
        mask = 0x02 | 0x04  # ALDO2 (Display) + ALDO3 (LoRa)
        if keep_imu:
            mask |= 0x08    # ALDO4 (BHI260AP)
        if keep_gnss:
            mask |= 0x10    # BLDO1 (GNSS)
        self._write8(_REG_LDO_ONOFF0, mask)

    def init_watch_s3(self):
        """Configure AXP2101 for T-Watch-S3: 100 mA charge cap (470 mAh cell) + S3 rails."""
        # Enable only battery voltage, TS, and VBUS ADCs (0x07); keep VSYS/DieTemp/GPADC off
        self._write8(_REG_ADC_EN, 0x07)
        # Enable cell charger + fuel gauge + button battery charger
        val = self._read8(_REG_CHG_GAUGE_EN)
        self._write8(_REG_CHG_GAUGE_EN, val | 0x0B)
        # CRITICAL: T-Watch-S3 has a 470 mAh battery; LilyGO warns charge current < 130 mA.
        # 0x04 = 100 mA constant-current charge limit.
        self._write8(_REG_ICC_CHG, 0x04)
        # Enable POK short/long press IRQs on IRQ1, disable noisy ones
        self._write8(_REG_IRQ_EN0, 0x00)
        self._write8(_REG_IRQ_EN1, IRQ1_POK_SHORT | IRQ1_POK_LONG)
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
        """Return 'short', 'long', or None, and clear pending IRQs."""
        s1 = self._read8(_REG_IRQ_STAT1)
        if s1:
            self._write8(_REG_IRQ_STAT1, s1)
            if s1 & IRQ1_POK_LONG:
                return "long"
            if s1 & IRQ1_POK_SHORT:
                return "short"
        # Clear any stray IRQ0/IRQ2 flags so open-drain PMU_IRQ (GPIO7) always releases high
        s0 = self._read8(_REG_IRQ_STAT0)
        if s0:
            self._write8(_REG_IRQ_STAT0, s0)
        s2 = self._read8(_REG_IRQ_STAT2)
        if s2:
            self._write8(_REG_IRQ_STAT2, s2)
        return None

    def clear_irqs(self):
        self._write8(_REG_IRQ_STAT0, 0xFF)
        self._write8(_REG_IRQ_STAT1, 0xFF)
        self._write8(_REG_IRQ_STAT2, 0xFF)

    def power_off(self):
        val = self._read8(_REG_COMMON_CFG)
        self._write8(_REG_COMMON_CFG, val | 0x01)
