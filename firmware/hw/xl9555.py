"""XINLUDA XL9555 16-bit I2C GPIO expander driver (I2C 0x20)."""

from micropython import const

XL9555_ADDR = const(0x20)

_REG_IN0  = const(0x00)
_REG_OUT0 = const(0x02)
_REG_CFG0 = const(0x06)

# T-Watch Ultra expander pin assignments
PIN_DRV_EN    = const(6)   # Haptic driver DRV2605 enable
PIN_DISP_EN   = const(7)   # Display power supply enable
PIN_TOUCH_RST = const(10)  # CST9217 touch reset
PIN_SD_DETECT = const(12)  # SD card insert detect (input)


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
