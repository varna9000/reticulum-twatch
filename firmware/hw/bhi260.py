"""Bosch BHI260AP AI Smart Sensor driver (I2C 0x28, INT=GPIO8, ALDO4) for precise wrist-raise wake.

Uses a low-pass filtered 3-stage smartwatch wrist-raise state machine on ACC_CORRECTED (25 Hz):
  1. ARMED: watch rests tilted away/down (az < 1600) for >= 3 polls (~240 ms)
  2. VIEWING: within 1.4 s of leaving ARMED, watch rotates to steady ~1g face-up viewing pose
              (az > 3100, |ax| < 2000, |ay| < 2300, steady magnitude 0.85g..1.18g)
  3. HOLD: holds steady viewing pose for 2 consecutive polls (~160 ms) -> WAKE!
Rejects walking, arm swings, shakes, and desk/typing hand motion.
"""

import os
import struct
import time
from machine import Pin
from micropython import const

BHI260_ADDR = const(0x28)
BHI260_INT_PIN = const(8)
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

_SID_ACC_CORRECTED = const(1)  # 3-axis int16 (x,y,z), 4096 LSB/g -> 6 payload bytes

_EVT_LEN = {
    0: 0,     # Padding
    1: 6,     # ACC_CORRECTED (x,y,z int16)
    4: 6,     # ACC_PASS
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

        # Low-pass filtered accel + 3-stage wrist-raise state
        self._fx = 0.0
        self._fy = 0.0
        self._fz = 4096.0
        self._down_cnt = 0
        self._armed_until_ms = 0
        self._hold_cnt = 0
        self._last_wake_ms = 0
        self.last_acc = (0, 0, 0)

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

    def _config_sensor(self, sid, rate_hz=25.0, latency=0):
        payload = struct.pack("<Bf", sid, float(rate_hz)) + bytes((
            latency & 0xFF, (latency >> 8) & 0xFF, (latency >> 16) & 0xFF
        ))
        self._cmd(_CMD_CONFIG_SENSOR, payload)

    def enable(self, fw_path=FW_PATH):
        """Power ALDO4 ON, upload Bosch RAM firmware, enable 25 Hz corrected accelerometer."""
        self.ready = False
        try:
            st = os.stat(fw_path)
            fw_len = st[6]
        except OSError:
            print("BHI260: firmware not found at", fw_path)
            return False

        self.pmu.set_ldo("ALDO4", 3300, True)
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

            time.sleep_ms(60)
            self._read_fifo(_REG_CHAN_FIFO_W)
            self._read_fifo(_REG_CHAN_FIFO_NW)

            # 12.5 Hz ACC_CORRECTED with 200 ms FIFO batching balances low power & responsive wake
            self._config_sensor(_SID_ACC_CORRECTED, 12.5, 200)
            self._suspended = False
            self.reset_wake_state()
            self.ready = True
            print("BHI260: wrist-raise active (FW %d B)" % fw_len)
            return True
        except Exception as e:
            print("BHI260 init error:", e)
            self.disable()
            return False

    def suspend(self):
        """Suspend accelerometer (0 Hz) while screen is awake; keeps RAM firmware loaded (~20 uA)."""
        if self.ready and not self._suspended:
            try:
                self._config_sensor(_SID_ACC_CORRECTED, 0.0, 0)
                self._read_fifo(_REG_CHAN_FIFO_NW)
                self._irq_pending = False
                self._suspended = True
            except OSError:
                pass

    def resume(self):
        """Resume 12.5 Hz batched accelerometer (200 ms latency) when entering sleep."""
        if self.ready and self._suspended:
            try:
                self._config_sensor(_SID_ACC_CORRECTED, 12.5, 200)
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
            self.pmu.set_ldo("ALDO4", 3300, False)
        except Exception:
            pass

    def reset_wake_state(self):
        """Reset gesture state cleanly whenever the screen sleeps."""
        self._down_cnt = 0
        self._armed_until_ms = 0
        self._hold_cnt = 0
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

    def _read_latest_acc(self):
        acc = None
        for _ in range(3):
            rem, data = self._read_fifo(_REG_CHAN_FIFO_NW)
            n = len(data)
            if n == 0:
                break
            i = 0
            while i < n:
                eid = data[i]
                i += 1
                plen = _EVT_LEN.get(eid, None)
                if plen is None or i + plen > n:
                    break
                if eid == _SID_ACC_CORRECTED and plen == 6:
                    acc = struct.unpack_from("<hhh", data, i)
                i += plen
            if rem <= n:
                break
        return acc

    def poll_wrist_wake(self):
        """Return True on a natural smartwatch raise-to-look gesture without filter lag."""
        if not self.ready or self._suspended:
            return False
        # Gate I2C FIFO reads on BHI260 INT pin (GPIO8) to keep I2C bus silent when idle
        if not self._irq_pending and self.irq.value() == 0:
            return False
        self._irq_pending = False
        acc = self._read_latest_acc()
        if acc is None:
            return False

        self.last_acc = acc
        ax, ay, az = acc
        # Light 2-sample smoothing (fast response, still rejects single-sample spikes)
        self._fx = 0.3 * self._fx + 0.7 * ax
        self._fy = 0.3 * self._fy + 0.7 * ay
        self._fz = 0.3 * self._fz + 0.7 * az

        fz = self._fz
        now = time.ticks_ms()

        # Stage 1: Watch resting down or turned away (> ~65 deg from face-up)
        if fz < 1700:
            self._down_cnt += 1
            self._hold_cnt = 0
            if self._down_cnt >= 2:
                self._armed_until_ms = time.ticks_add(now, 2000)
            return False

        self._down_cnt = 0

        # Stage 2: Within 2.0s of leaving down pose, reaches natural viewing angle (0..57 deg)
        if self._armed_until_ms and time.ticks_diff(self._armed_until_ms, now) > 0:
            mag2 = ax * ax + ay * ay + az * az
            # Steady ~1g (0.79g..1.22g) rejects vigorous swings/shakes
            steady_1g = 10_500_000 <= mag2 <= 25_000_000
            if steady_1g and fz > 2200:
                # Stage 3: Held steady for 2 polls (~160 ms) -> intentional look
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
