"""FocalTech FT6336U capacitive touch driver for LilyGO T-Watch-S3 (I2C1 0x38)."""

import time
from machine import Pin
from micropython import const

FT6336U_ADDR = const(0x38)
_REG_TD_STATUS = const(0x02)

# Gesture constants (kept identical to CST9217)
GESTURE_NONE  = const(0)
GESTURE_TAP   = const(1)
GESTURE_LEFT  = const(2)
GESTURE_RIGHT = const(3)
GESTURE_UP    = const(4)
GESTURE_DOWN  = const(5)


def parse_ft6336_point(buf, width=240, height=240):
    """Parse 5-byte FT6336U touch block starting at reg 0x02. Returns (x, y) or None."""
    touches = buf[0] & 0x0F
    if touches == 0 or touches > 2:
        return None
    event = (buf[1] >> 6) & 0x03
    # 0 = Press Down, 2 = Contact; 1 = Lift Up (not an active touch)
    if event == 1:
        return None
    x = ((buf[1] & 0x0F) << 8) | buf[2]
    y = ((buf[3] & 0x0F) << 8) | buf[4]
    if x >= width:
        x = width - 1
    if y >= height:
        y = height - 1
    return (x, y)


class FT6336U:
    def __init__(self, i2c, addr=FT6336U_ADDR, int_pin=16, width=240, height=240):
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
        self._buf = bytearray(5)

        self._down = False
        self._swiped = False
        self._start_x = 0
        self._start_y = 0
        self._last_x = 0
        self._last_y = 0
        self._down_ms = 0
        self._last_seen_ms = 0

    def _on_irq(self, pin):
        self._irq_fired = True

    def has_irq(self):
        return self._irq is not None and self._irq.value() == 0

    def reset_state(self):
        self._down = False
        self._swiped = False
        self._irq_fired = False

    def sleep(self):
        """Put FT6336U into low-power Monitor mode (safe without HW RST pin on T-Watch-S3)."""
        self.reset_state()
        try:
            self.i2c.writeto_mem(self.addr, 0x86, b"\x01")  # CTRL: auto-switch to monitor
            self.i2c.writeto_mem(self.addr, 0x87, b"\x01")  # TIMEENTERMONITOR: 1 s
            self.i2c.writeto_mem(self.addr, 0x89, b"\x28")  # PERIODMONITOR: slow scan
            self.i2c.writeto_mem(self.addr, 0xA5, b"\x01")  # PMODE: Monitor (low power)
        except OSError:
            pass

    def wake(self):
        """Restore FT6336U active touch scanning mode."""
        self.reset_state()
        try:
            self.i2c.writeto_mem(self.addr, 0xA5, b"\x00")  # PMODE: Active
        except OSError:
            pass

    def read_point(self):
        """Return (x, y) of primary active touch point, or None if not touched."""
        # Skip I2C1 polling while idle and no touch IRQ has fired
        if self._irq is not None and not self._down and not self._irq_fired and not self.has_irq():
            return None
        self._irq_fired = False
        try:
            self.i2c.readfrom_mem_into(self.addr, _REG_TD_STATUS, self._buf)
        except OSError:
            return None
        return parse_ft6336_point(self._buf, self.width, self.height)

    def poll_gesture(self):
        """Poll touch state; triggers swipes immediately mid-drag and taps on release."""
        pt = self.read_point()
        now = time.ticks_ms()
        if pt is not None:
            x, y = pt
            self._last_seen_ms = now
            if not self._down:
                self._down = True
                self._swiped = False
                self._start_x = x
                self._start_y = y
                self._down_ms = now
            self._last_x = x
            self._last_y = y
            if not self._swiped:
                dx = x - self._start_x
                dy = y - self._start_y
                adx = abs(dx)
                ady = abs(dy)
                if adx >= 32 and adx * 4 >= ady * 5:
                    self._swiped = True
                    return (GESTURE_RIGHT if dx > 0 else GESTURE_LEFT, x, y)
                if ady >= 32 and ady * 4 >= adx * 5:
                    self._swiped = True
                    return (GESTURE_DOWN if dy > 0 else GESTURE_UP, x, y)
            return None

        if not self._down:
            return None

        if time.ticks_diff(now, self._last_seen_ms) < 55:
            return None

        was_swiped = self._swiped
        self._down = False
        self._swiped = False
        if was_swiped:
            return None

        dx = self._last_x - self._start_x
        dy = self._last_y - self._start_y
        adx = abs(dx)
        ady = abs(dy)
        if adx >= 22 and adx > ady:
            return (GESTURE_RIGHT if dx > 0 else GESTURE_LEFT, self._last_x, self._last_y)
        if ady >= 22 and ady > adx:
            return (GESTURE_DOWN if dy > 0 else GESTURE_UP, self._last_x, self._last_y)
        return (GESTURE_TAP, self._last_x, self._last_y)
