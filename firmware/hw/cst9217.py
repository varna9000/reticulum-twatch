"""Hynitron CST9217 capacitive touch driver for LilyGO T-Watch Ultra (I2C 0x1A)."""

import time
from machine import Pin
from micropython import const

CST9217_ADDR = const(0x1A)
_REG_READ_HI = const(0xD0)
_REG_READ_LO = const(0x00)
_ACK         = const(0xAB)

# Gesture constants
GESTURE_NONE  = const(0)
GESTURE_TAP   = const(1)
GESTURE_LEFT  = const(2)
GESTURE_RIGHT = const(3)
GESTURE_UP    = const(4)
GESTURE_DOWN  = const(5)


class CST9217:
    def __init__(self, i2c, addr=CST9217_ADDR, int_pin=12, width=410, height=502):
        self.i2c = i2c
        self.addr = addr
        self.width = width
        self.height = height
        self._irq = Pin(int_pin, Pin.IN, Pin.PULL_UP) if int_pin is not None else None
        self._irq_fired = False
        if self._irq is not None:
            try:
                self._irq.irq(trigger=Pin.IRQ_FALLING, handler=self._on_irq)
            except Exception:
                pass
        self._cmd_read = bytes((_REG_READ_HI, _REG_READ_LO))
        self._cmd_ack = bytes((_REG_READ_HI, _REG_READ_LO, _ACK))
        self._buf = bytearray(15)

        # Simple gesture tracker state
        self._down = False
        self._start_x = 0
        self._start_y = 0
        self._last_x = 0
        self._last_y = 0
        self._down_ms = 0

    def _on_irq(self, pin):
        self._irq_fired = True

    def has_irq(self):
        return self._irq is not None and self._irq.value() == 0

    def reset_state(self):
        self._down = False
        self._irq_fired = False

    def read_point(self):
        """Return (x, y) of primary active touch point, or None if not touched."""
        # Skip I2C polling completely while idle and no touch IRQ has fired
        if self._irq is not None and not self._down and not self._irq_fired and not self.has_irq():
            return None
        self._irq_fired = False
        try:
            self.i2c.writeto(self.addr, self._cmd_read, False)
            self.i2c.readfrom_into(self.addr, self._buf)
            self.i2c.writeto(self.addr, self._cmd_ack)
        except OSError:
            return None

        b = self._buf
        if b[0] == _ACK or b[6] != _ACK or b[0] == 0x00:
            return None

        # Cover-screen palm gesture
        if (b[4] & 0xF0) and (b[4] >> 7) == 1:
            return None

        num = b[5] & 0x7F
        if num == 0 or num > 2:
            return None

        event = b[0] & 0x0F
        if event != 0x06:
            return None

        x = (b[1] << 4) | (b[3] >> 4)
        y = (b[2] << 4) | (b[3] & 0x0F)
        return (x, y)

    def poll_gesture(self):
        """Poll touch state and return (gesture, x, y) on finger release, else None."""
        pt = self.read_point()
        now = time.ticks_ms()
        if pt is not None:
            x, y = pt
            if not self._down:
                self._down = True
                self._start_x = x
                self._start_y = y
                self._down_ms = now
            self._last_x = x
            self._last_y = y
            return None

        if self._down:
            self._down = False
            dx = self._last_x - self._start_x
            dy = self._last_y - self._start_y
            adx = abs(dx)
            ady = abs(dy)
            if adx > 45 and adx > ady:
                return (GESTURE_RIGHT if dx > 0 else GESTURE_LEFT, self._last_x, self._last_y)
            if ady > 45 and ady > adx:
                return (GESTURE_DOWN if dy > 0 else GESTURE_UP, self._last_x, self._last_y)
            return (GESTURE_TAP, self._last_x, self._last_y)
        return None
