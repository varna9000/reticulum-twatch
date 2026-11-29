"""Bosch BMA423 / BMA456 3-axis accelerometer driver (I2C 0x19) for LilyGO T-Watch-S3.

No firmware blob required for basic 3-axis accelerometer readout. Uses the same
3-stage smartwatch wrist-raise wake state machine as BHI260AP so `main.py` can
treat both IMUs identically.
"""

import struct
import time
from machine import Pin
from micropython import const

BMA423_ADDR = const(0x19)
BMA423_INT_PIN = const(14)

_REG_CHIP_ID   = const(0x00)
_REG_DATA_8    = const(0x12)  # 6 bytes: X_LSB, X_MSB, Y_LSB, Y_MSB, Z_LSB, Z_MSB
_REG_ACC_CONF  = const(0x40)
_REG_ACC_RANGE = const(0x41)
_REG_PWR_CONF  = const(0x7C)
_REG_PWR_CTRL  = const(0x7D)
_REG_CMD       = const(0x7E)


class BMA423:
    def __init__(self, i2c, addr=BMA423_ADDR, int_pin=BMA423_INT_PIN):
        self.i2c = i2c
        self.addr = addr
        self.irq = Pin(int_pin, Pin.IN) if int_pin is not None else None
        self.ready = False
        self._suspended = False
        self._buf1 = bytearray(1)
        self._buf6 = bytearray(6)

        # Low-pass filtered accel (scaled to 4096 LSB/g to match BHI260AP thresholds)
        self._fx = 0.0
        self._fy = 0.0
        self._fz = 4096.0
        self._down_cnt = 0
        self._armed_until_ms = 0
        self._hold_cnt = 0
        self._last_wake_ms = 0
        self.last_acc = (0, 0, 0)

    def _w8(self, reg, val):
        self._buf1[0] = val & 0xFF
        self.i2c.writeto_mem(self.addr, reg, self._buf1)

    def _r8(self, reg):
        self.i2c.readfrom_mem_into(self.addr, reg, self._buf1)
        return self._buf1[0]

    def enable(self):
        """Initialize BMA423/BMA456 at 12.5 Hz, +/-4g range for low-power wrist-raise wake."""
        self.ready = False
        try:
            # Soft reset
            self._w8(_REG_CMD, 0xB6)
            time.sleep_ms(10)
            # Disable advanced power save before config writes
            self._w8(_REG_PWR_CONF, 0x00)
            time.sleep_ms(2)
            # Enable accelerometer
            self._w8(_REG_PWR_CTRL, 0x04)
            # ODR = 12.5 Hz (0x05), bandwidth = normal_avg4 (0x20), low-power -> 0x25
            self._w8(_REG_ACC_CONF, 0x25)
            # Range = +/-4g (0x01) -> 12-bit signed, 512 LSB/g
            self._w8(_REG_ACC_RANGE, 0x01)
            time.sleep_ms(5)
            cid = self._r8(_REG_CHIP_ID)
            self._suspended = False
            self.reset_wake_state()
            self.ready = True
            print("BMA423: wrist-raise active (chip 0x%02x)" % cid)
            return True
        except Exception as e:
            print("BMA423 init error:", e)
            self.disable()
            return False

    def suspend(self):
        """Put BMA423 into suspend (~3 uA) while screen is awake."""
        if self.ready and not self._suspended:
            try:
                self._w8(_REG_PWR_CTRL, 0x00)
                self._w8(_REG_PWR_CONF, 0x01)
                self._suspended = True
            except OSError:
                pass

    def resume(self):
        """Resume 12.5 Hz low-power accelerometer when entering sleep."""
        if self.ready and self._suspended:
            try:
                self._w8(_REG_PWR_CONF, 0x00)
                time.sleep_ms(2)
                self._w8(_REG_PWR_CTRL, 0x04)
                self._suspended = False
                self.reset_wake_state()
            except OSError:
                pass

    def disable(self):
        self.ready = False
        self._suspended = False
        try:
            self._w8(_REG_PWR_CTRL, 0x00)
            self._w8(_REG_PWR_CONF, 0x01)  # Advanced power save / suspend (~3 uA)
        except Exception:
            pass

    def reset_wake_state(self):
        self._down_cnt = 0
        self._armed_until_ms = 0
        self._hold_cnt = 0
        self._last_wake_ms = time.ticks_ms()

    def _read_acc_4096(self):
        """Read 3-axis acceleration scaled to 4096 LSB/g."""
        try:
            self.i2c.readfrom_mem_into(self.addr, _REG_DATA_8, self._buf6)
        except OSError:
            return None
        rx, ry, rz = struct.unpack_from("<hhh", self._buf6, 0)
        # BMA423 data is 12-bit signed left-aligned in 16-bit word -> (raw >> 4) is 512 LSB/g at +/-4g.
        # Multiply by 8 to normalize to 4096 LSB/g.
        return ((rx >> 4) * 8, (ry >> 4) * 8, (rz >> 4) * 8)

    def poll_wrist_wake(self):
        """Return True on a natural smartwatch raise-to-look gesture."""
        if not self.ready or self._suspended:
            return False
        acc = self._read_acc_4096()
        if acc is None:
            return False

        self.last_acc = acc
        ax, ay, az = acc
        self._fx = 0.3 * self._fx + 0.7 * ax
        self._fy = 0.3 * self._fy + 0.7 * ay
        self._fz = 0.3 * self._fz + 0.7 * az

        fz = self._fz
        now = time.ticks_ms()

        # Stage 1: Watch resting down or turned away
        if fz < 1700:
            self._down_cnt += 1
            self._hold_cnt = 0
            if self._down_cnt >= 2:
                self._armed_until_ms = time.ticks_add(now, 2000)
            return False

        self._down_cnt = 0

        # Stage 2: Within 2.0 s of leaving down pose, reaches natural face-up viewing angle
        if self._armed_until_ms and time.ticks_diff(self._armed_until_ms, now) > 0:
            mag2 = ax * ax + ay * ay + az * az
            steady_1g = 10_500_000 <= mag2 <= 25_000_000
            if steady_1g and fz > 2200:
                self._hold_cnt += 1
                if self._hold_cnt >= 2 and time.ticks_diff(now, self._last_wake_ms) > 1500:
                    self._armed_until_ms = 0
                    self._hold_cnt = 0
                    self._last_wake_ms = now
                    return True
            else:
                self._hold_cnt = 0
        else:
            self._armed_until_ms = 0
            self._hold_cnt = 0

        return False
