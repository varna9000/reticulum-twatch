"""CO5300 410x502 AMOLED driver over 1-bit SPI (opcode 0x02) for LilyGO T-Watch Ultra.

Uses a PSRAM-backed MicroPython FrameBuffer (RGB565) with partial dirty-rect flushes.
At 40 MHz 1-bit SPI, partial updates take ~5-15 ms and full screen takes ~82 ms.
"""

import time
import framebuf
from machine import Pin, SPI
from micropython import const

WIDTH = const(410)
HEIGHT = const(502)
_COL_OFFSET = const(22)  # 0x16 per LilyGoWatchUltra.cpp


from ui.colors import (
    rgb565,
    BLACK, WHITE, RED, GREEN, BLUE, CYAN, AMBER, GRAY, DGRAY,
    ICE, TEAL, DIM_HUD, OB_AMBER,
    PIP_HI, PIP_BRIGHT, PIP_MID, PIP_DARK, PIP_BG, PIP_WARN, PIP_RAD,
)


class CO5300:
    def __init__(
        self,
        spi_bus=2,
        sck=40,
        mosi=38,
        cs=41,
        rst=37,
        baudrate=40_000_000,
    ):
        self.width = WIDTH
        self.height = HEIGHT
        self._spi_bus = spi_bus
        self._sck_pin = sck
        self._mosi_pin = mosi
        self._baudrate = baudrate
        self._cs = Pin(cs, Pin.OUT, value=1)
        self._rst = Pin(rst, Pin.OUT, value=1) if rst is not None else None
        self._spi = None
        self._init_spi()
        # Allocate 410x502x2 = 411,640 byte framebuffer (lives in 8 MB PSRAM)
        self.buf = bytearray(WIDTH * HEIGHT * 2)
        self.fb = framebuf.FrameBuffer(self.buf, WIDTH, HEIGHT, framebuf.RGB565)
        self._mv = memoryview(self.buf)
        self._hdr = bytearray(4)
        self._win = bytearray(4)
        self._asleep = False
        self._brightness = 180

    def _init_spi(self):
        if self._spi is None:
            # Pass miso=None so SPI(2) never claims default GPIO37 (DISP_RST on Ultra)
            self._spi = SPI(
                self._spi_bus,
                baudrate=self._baudrate,
                polarity=0,
                phase=0,
                sck=Pin(self._sck_pin),
                mosi=Pin(self._mosi_pin),
                miso=None,
            )

    def _deinit_spi(self):
        if self._spi is not None:
            try:
                self._spi.deinit()
            except Exception:
                pass
            self._spi = None

    def _cmd(self, cmd, data=None):
        h = self._hdr
        h[0] = 0x02
        h[1] = 0x00
        h[2] = cmd
        h[3] = 0x00
        self._cs.value(0)
        self._spi.write(h)
        if data:
            self._spi.write(data)
        self._cs.value(1)

    def init(self):
        # Pulse CS low briefly before RST to guarantee exit if panel was ever in DSTB
        self._cs.value(0)
        time.sleep_ms(10)
        self._cs.value(1)
        time.sleep_ms(10)
        if self._rst is not None:
            self._rst.value(0)
            time.sleep_ms(20)
            self._rst.value(1)
            time.sleep_ms(120)

        self._cmd(0xFE, b"\x00")
        self._cmd(0xC4, b"\x80")  # SPI interface mode
        self._cmd(0x3A, b"\x55")  # RGB565 16-bit color
        self._cmd(0x35, b"\x00")  # TE on
        self._cmd(0x53, b"\x20")  # Brightness control block on
        self._cmd(0x63, b"\xFF")  # HBM brightness
        self._cmd(0x2A, b"\x00\x16\x01\xAF")  # Col 22..431 (410 px)
        self._cmd(0x2B, b"\x00\x00\x01\xF5")  # Row 0..501 (502 px)
        self._cmd(0x11)           # Sleep Out
        time.sleep_ms(120)
        self._cmd(0x29)           # Display On
        time.sleep_ms(20)
        self.set_brightness(self._brightness)
        self._asleep = False

    def set_brightness(self, level):
        level = max(0, min(255, int(level)))
        self._brightness = level
        if not self._asleep and self._spi is not None:
            self._cmd(0x51, bytes((level,)))

    def sleep(self):
        if not self._asleep:
            self._init_spi()
            self._cmd(0x28)  # Display Off
            time.sleep_ms(10)
            self._cmd(0x10)  # Sleep In
            time.sleep_ms(50)
            # Gate off ESP32-S3 SPI2 peripheral clock while panel is in Sleep In
            self._deinit_spi()
            self._asleep = True

    def wake(self):
        if self._asleep:
            self._init_spi()
            # Re-assert SPI/RGB565/brightness registers in case long VCI_EN=0 reset panel state
            self._cmd(0xFE, b"\x00")
            self._cmd(0xC4, b"\x80")  # SPI interface mode
            self._cmd(0x3A, b"\x55")  # RGB565 16-bit color
            self._cmd(0x53, b"\x20")  # Brightness control block on
            self._cmd(0x63, b"\xFF")  # HBM brightness
            self._cmd(0x11)           # Sleep Out
            time.sleep_ms(120)
            self._cmd(0x29)           # Display On
            time.sleep_ms(20)
            self._asleep = False
            self.set_brightness(self._brightness)

    def _set_window(self, x0, y0, x1, y1):
        w = self._win
        cx0 = x0 + _COL_OFFSET
        cx1 = x1 + _COL_OFFSET
        w[0] = cx0 >> 8
        w[1] = cx0 & 0xFF
        w[2] = cx1 >> 8
        w[3] = cx1 & 0xFF
        self._cmd(0x2A, w)
        w[0] = y0 >> 8
        w[1] = y0 & 0xFF
        w[2] = y1 >> 8
        w[3] = y1 & 0xFF
        self._cmd(0x2B, w)

    def flush(self):
        """Push the entire 410x502 framebuffer to the AMOLED."""
        if self._asleep or self._spi is None:
            return
        self._set_window(0, 0, WIDTH - 1, HEIGHT - 1)
        h = self._hdr
        h[0] = 0x02
        h[1] = 0x00
        h[2] = 0x2C
        h[3] = 0x00
        self._cs.value(0)
        self._spi.write(h)
        self._spi.write(self._mv)
        self._cs.value(1)

    def flush_rect(self, x, y, w, h):
        """Push a rectangular region (2-pixel aligned for CO5300)."""
        if self._asleep or self._spi is None:
            return
        x0 = max(0, x & ~1)
        y0 = max(0, y & ~1)
        x1 = min(WIDTH - 1, ((x + w + 1) & ~1) - 1)
        y1 = min(HEIGHT - 1, ((y + h + 1) & ~1) - 1)
        if x1 <= x0 or y1 <= y0:
            return

        # Fast path: full-width strip (contiguous in framebuffer!)
        if x0 == 0 and x1 == WIDTH - 1:
            self._set_window(0, y0, WIDTH - 1, y1)
            hdr = self._hdr
            hdr[0] = 0x02
            hdr[1] = 0x00
            hdr[2] = 0x2C
            hdr[3] = 0x00
            start = y0 * WIDTH * 2
            end = (y1 + 1) * WIDTH * 2
            self._cs.value(0)
            self._spi.write(hdr)
            self._spi.write(self._mv[start:end])
            self._cs.value(1)
            return

        # Sub-width rectangle: stream row slices
        self._set_window(x0, y0, x1, y1)
        hdr = self._hdr
        hdr[0] = 0x02
        hdr[1] = 0x00
        hdr[2] = 0x2C
        hdr[3] = 0x00
        row_bytes = (x1 - x0 + 1) * 2
        stride = WIDTH * 2
        self._cs.value(0)
        self._spi.write(hdr)
        mv = self._mv
        off = y0 * stride + x0 * 2
        for _ in range(y1 - y0 + 1):
            self._spi.write(mv[off:off + row_bytes])
            off += stride
        self._cs.value(1)
