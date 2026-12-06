"""Bosch BHI260AP AI Smart Sensor driver (I2C 0x28, INT=GPIO8, ALDO4=1.8V) for wrist-raise wake.

Uses the BHI260AP's built-in hardware WRIST_TILT_GESTURE virtual sensor (SID 67)
on the Wakeup FIFO (0x01) running natively on the sensor's Fuser2 DSP (~150 uA).
Zero I2C polling and zero ESP32-S3 wakeups while stationary or walking; asserts
HIRQ (GPIO8) HIGH only on an intentional wrist raise to wake ESP32 from lightsleep.
"""

import os
import struct
import time
from machine import Pin
from micropython import const

BHI260_ADDR = const(0x28)
BHI260_INT_PIN = const(8)
BHI260_VDD_MV = const(1800)  # ALDO4 = VDD1V8 (1.8V) per T-Watch Ultra schematic & LilyGoLib
FW_PATH = "/bhi260.fw"

_REG_CHAN_CMD     = const(0x00)
_REG_CHAN_FIFO_W  = const(0x01)
_REG_CHAN_FIFO_NW = const(0x02)
_REG_RESET_REQ    = const(0x14)
_REG_BOOT_STATUS  = const(0x25)

_CMD_UPLOAD_RAM    = const(0x0002)
_CMD_BOOT_RAM      = const(0x0003)
_CMD_CONFIG_SENSOR = const(0x000D)

_BST_HOST_READY  = const(0x10)
_BST_FW_VERIFIED = const(0x20)
_BST_FW_ERROR    = const(0x40)

_SID_WRIST_TILT_GESTURE = const(67)  # BHY2_SENSOR_ID_WRIST_TILT_GESTURE (0-byte wakeup event)

_EVT_LEN = {
    0: 0,     # Padding
    1: 6,     # ACC_CORRECTED (x,y,z int16)
    4: 6,     # ACC_PASS
    48: 0,    # TILT_DETECTOR (wakeup)
    57: 0,    # WAKE_GESTURE (wakeup)
    67: 0,    # WRIST_TILT_GESTURE (wakeup)
    245: 1,   # Small delta timestamp (NW)
    246: 2,   # Large delta timestamp (NW)
    247: 5,   # Full timestamp (NW)
    248: 3,   # Meta event (NW)
    251: 1,   # Small delta timestamp (W)
    252: 2,   # Large delta timestamp (W)
    253: 5,   # Full timestamp (W)
    254: 3,   # Meta event (W)
}


class BHI260AP:
    def __init__(self, i2c, pmu, addr=BHI260_ADDR, int_pin=BHI260_INT_PIN):
        self.i2c = i2c
        self.pmu = pmu
        self.addr = addr
        self.irq = Pin(int_pin, Pin.IN)
        self.ready = False
        self._suspended = False
        self._irq_pending = False
        self._wake_cb = None
        try:
            self.irq.irq(trigger=Pin.IRQ_RISING, handler=self._on_irq)
        except Exception:
            pass
        self._buf1 = bytearray(1)
        self._fifo = bytearray(194)
        self._last_wake_ms = 0

    def _on_irq(self, pin):
        self._irq_pending = True
        cb = self._wake_cb
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def set_wake_callback(self, cb):
        """Register an ISR-safe callback (e.g. ThreadSafeFlag.set) for IMU FIFO IRQ."""
        self._wake_cb = cb

    def _r8(self, reg):
        self.i2c.readfrom_mem_into(self.addr, reg, self._buf1)
        return self._buf1[0]

    def _w8(self, reg, val):
        self._buf1[0] = val & 0xFF
        self.i2c.writeto_mem(self.addr, reg, self._buf1)

    def _cmd(self, cmd_id, payload=b""):
        pad = (-len(payload)) & 3
        total = len(payload) + pad
        hdr = struct.pack("<HH", cmd_id, total)
        pkt = hdr + payload + (b"\x00" * pad)
        self.i2c.writeto_mem(self.addr, _REG_CHAN_CMD, pkt)

    def _config_sensor(self, sid, rate_hz=1.0, latency=0):
        payload = struct.pack("<Bf", sid, float(rate_hz)) + bytes((
            latency & 0xFF, (latency >> 8) & 0xFF, (latency >> 16) & 0xFF
        ))
        self._cmd(_CMD_CONFIG_SENSOR, payload)

    def _drain_fifo(self, reg):
        for _ in range(4):
            rem, data = self._read_fifo(reg)
            if rem == 0 or rem <= len(data):
                break

    def enable(self, fw_path=FW_PATH):
        """Power ALDO4 ON at 1.8V, upload Bosch RAM firmware, arm hardware wrist-tilt wake."""
        self.ready = False
        try:
            st = os.stat(fw_path)
            fw_len = st[6]
        except OSError:
            print("BHI260: firmware not found at", fw_path)
            return False

        self.pmu.set_ldo("ALDO4", BHI260_VDD_MV, True)
        time.sleep_ms(30)

        try:
            self._w8(_REG_RESET_REQ, 0x01)
            t0 = time.ticks_ms()
            while time.ticks_diff(time.ticks_ms(), t0) < 1000:
                if self._r8(_REG_BOOT_STATUS) & _BST_HOST_READY:
                    break
                time.sleep_ms(10)
            else:
                print("BHI260: host interface not ready")
                return False

            pad = (-fw_len) & 3
            words = (fw_len + pad) // 4
            hdr = struct.pack("<HH", _CMD_UPLOAD_RAM, words)
            with open(fw_path, "rb") as f:
                first = f.read(252)
                self.i2c.writeto_mem(self.addr, _REG_CHAN_CMD, hdr + first)
                while True:
                    chunk = f.read(256)
                    if not chunk:
                        break
                    self.i2c.writeto_mem(self.addr, _REG_CHAN_CMD, chunk)
                if pad:
                    self.i2c.writeto_mem(self.addr, _REG_CHAN_CMD, b"\x00" * pad)

            t0 = time.ticks_ms()
            while time.ticks_diff(time.ticks_ms(), t0) < 1500:
                bs = self._r8(_REG_BOOT_STATUS)
                if bs & _BST_FW_ERROR:
                    print("BHI260: FW verify error", hex(bs))
                    return False
                if bs & _BST_FW_VERIFIED:
                    break
                time.sleep_ms(10)

            self._cmd(_CMD_BOOT_RAM)
            t0 = time.ticks_ms()
            while time.ticks_diff(time.ticks_ms(), t0) < 1500:
                bs = self._r8(_REG_BOOT_STATUS)
                if (bs & _BST_HOST_READY) and (bs & _BST_FW_VERIFIED):
                    break
                time.sleep_ms(10)

            time.sleep_ms(80)
            self._drain_fifo(_REG_CHAN_FIFO_W)
            self._drain_fifo(_REG_CHAN_FIFO_NW)

            # Hardware WRIST_TILT_GESTURE (SID 67): zero ESP32 wakeups until wrist raised
            self._config_sensor(_SID_WRIST_TILT_GESTURE, 1.0, 0)
            self._suspended = False
            self.reset_wake_state()
            self.ready = True
            print("BHI260: HW wrist-tilt active @ 1.8V (FW %d B)" % fw_len)
            return True
        except Exception as e:
            print("BHI260 init error:", e)
            self.disable()
            return False

    def suspend(self):
        """Suspend wrist-tilt sensor (0 Hz) while screen is awake; keeps RAM firmware loaded (~20 uA)."""
        if self.ready and not self._suspended:
            try:
                self._config_sensor(_SID_WRIST_TILT_GESTURE, 0.0, 0)
                self._drain_fifo(_REG_CHAN_FIFO_W)
                self._drain_fifo(_REG_CHAN_FIFO_NW)
                self._irq_pending = False
                self._suspended = True
            except OSError:
                pass

    def resume(self):
        """Resume hardware wrist-tilt gesture wakeup (SID 67) when entering sleep."""
        if self.ready and self._suspended:
            try:
                self._drain_fifo(_REG_CHAN_FIFO_W)
                self._config_sensor(_SID_WRIST_TILT_GESTURE, 1.0, 0)
                self._suspended = False
                self._irq_pending = False
                self.reset_wake_state()
            except OSError:
                pass

    def disable(self):
        self.ready = False
        self._suspended = False
        self._irq_pending = False
        try:
            self.pmu.set_ldo("ALDO4", BHI260_VDD_MV, False)
        except Exception:
            pass

    def reset_wake_state(self):
        """Reset debounce timer cleanly whenever the screen sleeps."""
        self._last_wake_ms = time.ticks_ms()

    def _read_fifo(self, reg):
        try:
            self.i2c.readfrom_mem_into(self.addr, reg, self._fifo)
        except OSError:
            return (0, b"")
        rem = self._fifo[0] | (self._fifo[1] << 8)
        if rem == 0 or rem == 0xFFFF:
            return (0, b"")
        n = min(rem, len(self._fifo) - 2)
        return (rem, memoryview(self._fifo)[2:2 + n])

    def poll_wrist_wake(self):
        """Return True if BHI260AP hardware WRIST_TILT_GESTURE fired on Wakeup FIFO."""
        if not self.ready or self._suspended:
            return False
        # Gate I2C FIFO reads on BHI260 HIRQ pin (GPIO8) to keep I2C bus silent when idle
        if not self._irq_pending and self.irq.value() == 0:
            return False
        self._irq_pending = False

        detected = False
        for _ in range(4):
            rem, data = self._read_fifo(_REG_CHAN_FIFO_W)
            n = len(data)
            if n == 0:
                break
            i = 0
            while i < n:
                eid = data[i]
                i += 1
                if eid == _SID_WRIST_TILT_GESTURE:
                    detected = True
                    continue
                plen = _EVT_LEN.get(eid, None)
                if plen is None or i + plen > n:
                    break
                i += plen
            if rem <= n:
                break

        # If a meta/non-wakeup event kept HIRQ high, drain FIFO_NW so GPIO8 releases for EXT1 sleep
        if self.irq.value() == 1:
            self._drain_fifo(_REG_CHAN_FIFO_NW)

        if detected:
            now = time.ticks_ms()
            if time.ticks_diff(now, self._last_wake_ms) > 1500:
                self._last_wake_ms = now
                return True
        return False
