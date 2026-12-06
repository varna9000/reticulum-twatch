"""XINLUDA XL9555 16-bit I2C GPIO expander driver (I2C 0x20)."""

from micropython import const

XL9555_ADDR = const(0x20)

_REG_IN0  = const(0x00)
_REG_OUT0 = const(0x02)
_REG_CFG0 = const(0x06)

# T-Watch Ultra expander pin assignments (verified against schematic & pins_arduino.h)
# Port 0 = bits 0..7 (P00..P07), Port 1 = bits 8..15 (P10..P17)
PIN_DRV_EN     = const(6)   # P06: Haptic driver DRV2605 enable (M_EN)
PIN_DISP_EN    = const(7)   # P07: AMOLED display VCI/boost power enable (VCI_EN)
PIN_TOUCH_RST  = const(8)   # P10: CST9217 touch reset (TP_RST)
PIN_SD_DETECT  = const(10)  # P12: SD card insert detect (SD_DET, input)
PIN_LORA_RF_SW = const(11)  # P13: SKY13453 LoRa RF switch (LORA_SEL: 1=built-in ant)


class XL9555:
    def __init__(self, i2c, addr=XL9555_ADDR):
        self.i2c = i2c
        self.addr = addr
        self._buf = bytearray(2)
        # Read current output & config registers
        self._out = self._read16(_REG_OUT0)
        self._cfg = self._read16(_REG_CFG0)

    def _read16(self, reg):
        self.i2c.readfrom_mem_into(self.addr, reg, self._buf)
        return self._buf[0] | (self._buf[1] << 8)

    def _write16(self, reg, val):
        self._buf[0] = val & 0xFF
        self._buf[1] = (val >> 8) & 0xFF
        self.i2c.writeto_mem(self.addr, reg, self._buf)

    def set_output(self, pin, value=None):
        """Configure pin (0..15) as output and optionally set level."""
        self._cfg &= ~(1 << pin)
        if value is not None:
            if value:
                self._out |= (1 << pin)
            else:
                self._out &= ~(1 << pin)
            self._write16(_REG_OUT0, self._out)
        self._write16(_REG_CFG0, self._cfg)

    def set_input(self, pin):
        self._cfg |= (1 << pin)
        self._write16(_REG_CFG0, self._cfg)

    def write(self, pin, value):
        if value:
            self._out |= (1 << pin)
        else:
            self._out &= ~(1 << pin)
        self._write16(_REG_OUT0, self._out)

    def read(self, pin):
        return (self._read16(_REG_IN0) >> pin) & 1
