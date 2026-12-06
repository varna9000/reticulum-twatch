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
        # PCB has external 10K pull-up (R30) to LCD_VDD; avoid internal pull-up leakage
        self._irq = Pin(int_pin, Pin.IN) if int_pin is not None else None
        self._irq_fired = False
        if self._irq is not None:
            try:
                self._irq.irq(trigger=Pin.IRQ_FALLING, handler=self._on_irq)
            except Exception:
                pass
        self._cmd_read = bytes((_REG_READ_HI, _REG_READ_LO))
        self._cmd_ack = bytes((_REG_READ_HI, _REG_READ_LO, _ACK))
        self._cmd_debug = b"\xD1\x01"
        self._cmd_sleep = b"\xD1\x05"
        self._buf = bytearray(15)

        # Gesture tracker state (with instant mid-swipe trigger + frame-drop debounce)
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
        """Enter CST9217 deep sleep (~3.4 uA per LilyGoLib/TouchDrvCST92xx.cpp).

        Must be woken via hardware TP_RST (XL9555 bit 8) LOW->HIGH pulse.
        """
        self.reset_state()
        try:
            self.i2c.writeto(self.addr, self._cmd_debug)
            time.sleep_ms(5)
            self.i2c.writeto(self.addr, self._cmd_sleep)
        except OSError:
            pass

    def _read_raw_status(self):
        """Read one CST9217 frame when IRQ is ready.

        Returns:
          (x, y)  -> active finger contact
          False   -> hardware finger lift-up (event != 0x06 or num == 0)
          None    -> no new frame ready yet (do NOT terminate an active drag!)
        """
        if self._irq is not None and not self._irq_fired and not self.has_irq():
            return None
        self._irq_fired = False
        try:
            self.i2c.writeto(self.addr, self._cmd_read, False)
            self.i2c.readfrom_into(self.addr, self._buf)
            self.i2c.writeto(self.addr, self._cmd_ack)
        except OSError:
            return None

        b = self._buf
        # Buffer already ACKed / not ready yet -> no new frame
        if b[0] == _ACK or b[6] != _ACK:
            return None

        # Cover-screen palm gesture -> treat as release
        if (b[4] & 0xF0) and (b[4] >> 7) == 1:
            return False

        num = b[5] & 0x7F
        event = b[0] & 0x0F
        if b[0] == 0x00 or num == 0 or num > 2 or event != 0x06:
            return False

        x = (b[1] << 4) | (b[3] >> 4)
        y = (b[2] << 4) | (b[3] & 0x0F)
        return (x, y)

    def read_point(self):
        """Return (x, y) of primary active touch point, or None if not touched."""
        res = self._read_raw_status()
        return res if isinstance(res, tuple) else None

    def poll_gesture(self):
        """Poll touch state; triggers swipes immediately mid-drag and taps on release."""
        res = self._read_raw_status()
        now = time.ticks_ms()

        if isinstance(res, tuple):
            x, y = res
            self._last_seen_ms = now
            if not self._down:
                self._down = True
                self._swiped = False
                self._start_x = x
                self._start_y = y
                self._down_ms = now
            self._last_x = x
            self._last_y = y

            # Instant mid-swipe trigger once finger clearly exceeds 42 px along one axis
            if not self._swiped:
                dx = x - self._start_x
                dy = y - self._start_y
                adx = abs(dx)
                ady = abs(dy)
                if adx >= 42 and adx * 4 >= ady * 5:
                    self._swiped = True
                    return (GESTURE_RIGHT if dx > 0 else GESTURE_LEFT, x, y)
                if ady >= 42 and ady * 4 >= adx * 5:
                    self._swiped = True
                    return (GESTURE_DOWN if dy > 0 else GESTURE_UP, x, y)
            return None

        if not self._down:
            return None

        # If no new frame arrived yet (None), hold active drag for 65 ms before assuming lift-off
        if res is None and time.ticks_diff(now, self._last_seen_ms) < 65:
            return None

        # Finger released (explicit lift-up event or 65 ms idle timeout)
        was_swiped = self._swiped
        self._down = False
        self._swiped = False
        if was_swiped:
            return None

        dx = self._last_x - self._start_x
        dy = self._last_y - self._start_y
        adx = abs(dx)
        ady = abs(dy)
        if adx >= 28 and adx > ady:
            return (GESTURE_RIGHT if dx > 0 else GESTURE_LEFT, self._last_x, self._last_y)
        if ady >= 28 and ady > adx:
            return (GESTURE_DOWN if dy > 0 else GESTURE_UP, self._last_x, self._last_y)
        return (GESTURE_TAP, self._last_x, self._last_y)
