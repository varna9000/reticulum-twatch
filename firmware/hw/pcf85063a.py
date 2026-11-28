"""NXP PCF85063A (reg 0x04) & PCF8563 (reg 0x02) Real-Time Clock driver (I2C 0x51)."""

from micropython import const

PCF85063A_ADDR = const(0x51)
_REG_SEC_85063 = const(0x04)
_REG_SEC_8563  = const(0x02)


def _bcd2bin(b):
    return ((b >> 4) * 10) + (b & 0x0F)


def _bin2bcd(v):
    return ((v // 10) << 4) | (v % 10)


class PCF85063A:
    def __init__(self, i2c, addr=PCF85063A_ADDR, reg_sec=_REG_SEC_85063):
        self.i2c = i2c
        self.addr = addr
        self._reg_sec = reg_sec
        self._buf = bytearray(7)

    def datetime(self, dt=None):
        """Get or set (year, month, day, weekday, hour, minute, second)."""
        if dt is None:
            self.i2c.readfrom_mem_into(self.addr, self._reg_sec, self._buf)
            b = self._buf
            sec = _bcd2bin(b[0] & 0x7F)
            minute = _bcd2bin(b[1] & 0x7F)
            hour = _bcd2bin(b[2] & 0x3F)
            day = _bcd2bin(b[3] & 0x3F)
            wday = b[4] & 0x07
            month = _bcd2bin(b[5] & 0x1F)
            year = 2000 + _bcd2bin(b[6])
            return (year, month, day, wday, hour, minute, sec)

        year, month, day, wday, hour, minute, sec = dt
        b = self._buf
        b[0] = _bin2bcd(sec) & 0x7F  # clears OS / VL flag
        b[1] = _bin2bcd(minute)
        b[2] = _bin2bcd(hour)
        b[3] = _bin2bcd(day)
        b[4] = wday & 0x07
        b[5] = _bin2bcd(month)
        b[6] = _bin2bcd(year - 2000)
        self.i2c.writeto_mem(self.addr, self._reg_sec, b)


class PCF8563(PCF85063A):
    """NXP PCF8563 RTC used on LilyGO T-Watch-S3 (same BCD layout at reg 0x02)."""

    def __init__(self, i2c, addr=PCF85063A_ADDR):
        super().__init__(i2c, addr=addr, reg_sec=_REG_SEC_8563)
