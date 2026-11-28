"""ST7789V3 240x240 IPS TFT SPI driver for LilyGO T-Watch-S3.

Uses a PSRAM-backed MicroPython FrameBuffer (RGB565) with PWM backlight on GPIO45.
Matches the CO5300 driver surface (`fb`, `width`, `height`, `init`, `set_brightness`,
`sleep`, `wake`, `flush`, `flush_rect`).
"""

import time
import framebuf
from machine import Pin, PWM, SPI
from micropython import const

WIDTH = const(240)
HEIGHT = const(240)


class ST7789:
    def __init__(
        self,
        spi_bus=2,
        sck=18,
        mosi=13,
        cs=12,
        dc=38,
        rst=None,
        bl=45,
        baudrate=40_000_000,
    ):
        self.width = WIDTH
        self.height = HEIGHT
        self._cs = Pin(cs, Pin.OUT, value=1)
        self._dc = Pin(dc, Pin.OUT, value=1)
        self._rst = Pin(rst, Pin.OUT, value=1) if rst is not None else None
        self._bl_pwm = PWM(Pin(bl), freq=1000, duty_u16=0) if bl is not None else None
        self._spi = SPI(
            spi_bus,
            baudrate=baudrate,
            polarity=0,
            phase=0,
            sck=Pin(sck),
            mosi=Pin(mosi),
        )
        # 240x240x2 = 115,200 bytes (lives in 8 MB OPI PSRAM)
        self.buf = bytearray(WIDTH * HEIGHT * 2)
        self.fb = framebuf.FrameBuffer(self.buf, WIDTH, HEIGHT, framebuf.RGB565)
        self._mv = memoryview(self.buf)
        self._cmd1 = bytearray(1)
        self._win = bytearray(4)
        self._asleep = False
        self._brightness = 180

    def _cmd(self, cmd, data=None):
        self._cmd1[0] = cmd
        self._cs.value(0)
        self._dc.value(0)
        self._spi.write(self._cmd1)
        if data:
            self._dc.value(1)
            self._spi.write(data)
        self._cs.value(1)

    def init(self):
        if self._rst is not None:
            self._rst.value(0)
            time.sleep_ms(20)
            self._rst.value(1)
            time.sleep_ms(120)

        self._cmd(0x01)           # SWRESET
        time.sleep_ms(120)
        self._cmd(0x11)           # SLPOUT
        time.sleep_ms(120)
        self._cmd(0x3A, b"\x55")  # COLMOD: 16-bit RGB565
        self._cmd(0x36, b"\x00")  # MADCTL: portrait RGB (flip to 0xC0 if panel is 180 deg rotated)
        self._cmd(0x21)           # INVON (IPS panel requires inversion ON)
        self._cmd(0x13)           # NORON
        self._set_window(0, 0, WIDTH - 1, HEIGHT - 1)
        self._cmd(0x29)           # DISPON
        time.sleep_ms(20)
        self.set_brightness(self._brightness)
        self._asleep = False

    def set_brightness(self, level):
        level = max(0, min(255, int(level)))
        self._brightness = level
        if self._bl_pwm is not None and not self._asleep:
            self._bl_pwm.duty_u16((level * 65535) // 255)

    def sleep(self):
        if not self._asleep:
            if self._bl_pwm is not None:
                self._bl_pwm.duty_u16(0)
            self._cmd(0x28)  # DISPOFF
            time.sleep_ms(10)
            self._cmd(0x10)  # SLPIN
            time.sleep_ms(50)
            self._asleep = True

    def wake(self):
        if self._asleep:
            self._cmd(0x11)  # SLPOUT
            time.sleep_ms(120)
            self._cmd(0x29)  # DISPON
            time.sleep_ms(20)
            self._asleep = False
            self.set_brightness(self._brightness)

    def _set_window(self, x0, y0, x1, y1):
        w = self._win
        w[0] = x0 >> 8
        w[1] = x0 & 0xFF
        w[2] = x1 >> 8
        w[3] = x1 & 0xFF
        self._cmd(0x2A, w)
        w[0] = y0 >> 8
        w[1] = y0 & 0xFF
        w[2] = y1 >> 8
        w[3] = y1 & 0xFF
        self._cmd(0x2B, w)

    def flush(self):
        """Push the entire 240x240 framebuffer to the ST7789."""
        self._set_window(0, 0, WIDTH - 1, HEIGHT - 1)
        self._cmd1[0] = 0x2C
        self._cs.value(0)
        self._dc.value(0)
        self._spi.write(self._cmd1)
        self._dc.value(1)
        self._spi.write(self._mv)
        self._cs.value(1)

    def flush_rect(self, x, y, w, h):
        """Push a rectangular region to the ST7789."""
        x0 = max(0, int(x))
        y0 = max(0, int(y))
        x1 = min(WIDTH - 1, x0 + int(w) - 1)
        y1 = min(HEIGHT - 1, y0 + int(h) - 1)
        if x1 < x0 or y1 < y0:
            return

        self._set_window(x0, y0, x1, y1)
        self._cmd1[0] = 0x2C
        self._cs.value(0)
        self._dc.value(0)
        self._spi.write(self._cmd1)
        self._dc.value(1)
        if x0 == 0 and x1 == WIDTH - 1:
            start = y0 * WIDTH * 2
            end = (y1 + 1) * WIDTH * 2
            self._spi.write(self._mv[start:end])
        else:
            row_bytes = (x1 - x0 + 1) * 2
            stride = WIDTH * 2
            mv = self._mv
            off = y0 * stride + x0 * 2
            for _ in range(y1 - y0 + 1):
                self._spi.write(mv[off:off + row_bytes])
                off += stride
        self._cs.value(1)
