"""TI DRV2605 haptic motor driver (I2C 0x5A)."""

from micropython import const

DRV2605_ADDR = const(0x5A)

_REG_MODE     = const(0x01)
_REG_LIBRARY  = const(0x03)
_REG_WAVESEQ1 = const(0x04)
_REG_WAVESEQ2 = const(0x05)
_REG_GO       = const(0x0C)
_REG_FEEDBACK = const(0x1A)

# Useful built-in waveform IDs (ERM/LRA library)
FX_SHARP_CLICK  = const(1)
FX_STRONG_CLICK = const(10)
FX_DOUBLE_CLICK = const(12)
FX_ALERT_BUZZ   = const(47)
FX_LONG_BUZZ    = const(52)


class DRV2605:
    def __init__(self, i2c, addr=DRV2605_ADDR):
        self.i2c = i2c
        self.addr = addr
        self._buf = bytearray(1)

    def _write8(self, reg, val):
        self._buf[0] = val & 0xFF
        self.i2c.writeto_mem(self.addr, reg, self._buf)

    def init(self):
        # Internal trigger mode, exit standby
        self._write8(_REG_MODE, 0x00)
        # Select library 1 (TS2200 A)
        self._write8(_REG_LIBRARY, 0x01)

    def standby(self):
        # Enter software standby (bit 6 = STANDBY)
        self._write8(_REG_MODE, 0x40)

    def play(self, effect=FX_STRONG_CLICK):
        self._write8(_REG_WAVESEQ1, effect)
        self._write8(_REG_WAVESEQ2, 0)
        self._write8(_REG_GO, 1)
