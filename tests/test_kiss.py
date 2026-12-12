"""Host-side unit tests for RNode KISS framing, escaping, and command dispatch."""

import struct
import sys
import types
import unittest

# Stub MicroPython-only modules for host testing
mp = types.ModuleType("micropython")
mp.const = lambda x: x
sys.modules["micropython"] = mp

bt = types.ModuleType("bluetooth")
bt.UUID = lambda s: s.encode() if isinstance(s, str) else s
bt.FLAG_READ = 8
bt.FLAG_WRITE = 1
bt.FLAG_WRITE_NO_RESPONSE = 2
bt.FLAG_NOTIFY = 4
class _FakeBLE:
    def __init__(self):
        self._active = False
        self.calls = []
        self._gatts_data = {}

    def active(self, *a):
        if not a:
            return self._active
        self.calls.append(("active", a[0]))
        self._active = bool(a[0])
        return self._active

    def config(self, **kw):
        self.calls.append(("config", kw))

    def irq(self, cb):
        self.calls.append(("irq", cb))
        self._irq_cb = cb

    def gatts_register_services(self, svcs):
        self.calls.append(("gatts_register_services", len(svcs)))
        if len(svcs) == 2:
            return ((1, 2), (3,))
        return ((1, 2),)

    def gatts_set_buffer(self, *a):
        self.calls.append(("gatts_set_buffer", a))

    def gatts_read(self, handle):
        return self._gatts_data.get(handle, b"")

    def gap_advertise(self, *a, **kw):
        self.calls.append(("gap_advertise", a, kw))

    def gap_disconnect(self, conn):
        self.calls.append(("gap_disconnect", conn))
bt.BLE = _FakeBLE
sys.modules["bluetooth"] = bt

ua = types.ModuleType("uasyncio")
sys.modules["uasyncio"] = ua

import time
if not hasattr(time, "ticks_ms"):
    time.ticks_ms = lambda: int(time.monotonic() * 1000)
    time.ticks_add = lambda a, b: a + b
    time.ticks_diff = lambda a, b: a - b

sys.path.insert(0, "firmware")

from app.state import WatchState
from radio.rnode_ble import (
    RNodeBLEBridge,
    kiss_frame,
    parse_cts_current_time,
    FEND, FESC, TFEND, TFESC,
    CMD_DETECT, DETECT_REQ, DETECT_RESP,
    CMD_FW_VERSION, CMD_PLATFORM, CMD_MCU,
    CMD_FREQUENCY, CMD_BANDWIDTH, CMD_TXPOWER, CMD_SF, CMD_CR,
    CMD_RADIO_STATE, RADIO_STATE_ON, RADIO_STATE_OFF,
    CMD_DATA, CMD_READY, CMD_STAT_RSSI, CMD_STAT_SNR, CMD_TIME,
)


class TestRNodeKISS(unittest.TestCase):
    def setUp(self):
        self.state = WatchState()
        self.tx_pkts = []
        self.cfgs = []
        self.synced_times = []
        self.bridge = RNodeBLEBridge(
            self.state,
            on_ble_tx=lambda p: self.tx_pkts.append(p),
            on_radio_config=lambda c: self.cfgs.append(c),
            on_time_sync=lambda ts, tz=None: self.synced_times.append((ts, tz)),
        )
        self.bridge._conn = 1  # Simulate connected BLE central

    def test_detect_and_version_handshake(self):
        handshake = (
            kiss_frame(CMD_DETECT, bytes([DETECT_REQ]))
            + kiss_frame(CMD_FW_VERSION, b"\x00")
            + kiss_frame(CMD_PLATFORM, b"\x00")
            + kiss_frame(CMD_MCU, b"\x00")
        )
        self.bridge._feed_kiss(handshake)
        self.assertEqual(len(self.bridge._tx_frames), 4)
        self.assertEqual(self.bridge._tx_frames[0], kiss_frame(CMD_DETECT, bytes([DETECT_RESP])))
        self.assertEqual(self.bridge._tx_frames[1][1], CMD_FW_VERSION)
        self.assertEqual(self.bridge._tx_frames[2], kiss_frame(CMD_PLATFORM, b"\x80"))
        self.assertEqual(self.bridge._tx_frames[3], kiss_frame(CMD_MCU, b"\x02"))

    def test_radio_config_and_data_with_escape_bytes(self):
        cfg = (
            kiss_frame(CMD_FREQUENCY, struct.pack(">I", 869525000))
            + kiss_frame(CMD_BANDWIDTH, struct.pack(">I", 125000))
            + kiss_frame(CMD_SF, bytes([8]))
            + kiss_frame(CMD_CR, bytes([5]))
            + kiss_frame(CMD_TXPOWER, bytes([14]))
            + kiss_frame(CMD_RADIO_STATE, bytes([RADIO_STATE_ON]))
        )
        self.bridge._feed_kiss(cfg)
        self.assertTrue(self.state.ble_radio_on)
        self.assertEqual(len(self.cfgs), 1)
        self.assertAlmostEqual(self.cfgs[0]["freq_khz"], 869525.0)
        self.assertEqual(self.cfgs[0]["bw"], "125")
        self.assertEqual(self.cfgs[0]["sf"], 8)
        self.assertEqual(self.cfgs[0]["coding_rate"], 5)
        self.assertEqual(self.cfgs[0]["tx_power"], 14)

        # Test payload containing FEND (0xC0) and FESC (0xDB) bytes
        raw_pkt = bytes([0x01, FEND, 0x42, FESC, TFEND, TFESC, 0xFF])
        self.bridge._tx_frames.clear()
        self.bridge._feed_kiss(kiss_frame(CMD_DATA, raw_pkt))
        self.assertEqual(self.tx_pkts, [raw_pkt])
        self.assertEqual(self.bridge._tx_frames[-1], kiss_frame(CMD_READY, b"\x01"))

    def test_rx_packet_sends_rssi_snr_data(self):
        self.bridge.radio_state = RADIO_STATE_ON
        self.bridge.send_rx_packet(b"\xAA\xBB\xC0\xDB", rssi=-85, snr=7.5)
        self.assertEqual(len(self.bridge._tx_frames), 3)
        self.assertEqual(self.bridge._tx_frames[0], kiss_frame(CMD_STAT_RSSI, bytes([-85 + 157])))
        self.assertEqual(self.bridge._tx_frames[1], kiss_frame(CMD_STAT_SNR, bytes([int(7.5 * 4)])))
        self.assertEqual(self.bridge._tx_frames[2], kiss_frame(CMD_DATA, b"\xAA\xBB\xC0\xDB"))

        # Guard: SNR=-16.0 (-64 -> 0xC0=FEND) and SNR=-9.25 (-37 -> 0xDB=FESC) must stay 4-byte unescaped frames
        self.bridge._tx_frames.clear()
        self.bridge.send_rx_packet(b"\x01", rssi=-80, snr=-16.0)
        self.assertEqual(len(self.bridge._tx_frames[1]), 4)
        self.assertEqual(self.bridge._tx_frames[1][2], 0xBF)
        self.bridge._tx_frames.clear()
        self.bridge.send_rx_packet(b"\x01", rssi=-80, snr=-9.25)
        self.assertEqual(len(self.bridge._tx_frames[1]), 4)
        self.assertEqual(self.bridge._tx_frames[1][2], 0xDA)

    def test_cmd_time_sync(self):
        # Reject stale timestamps <= 1_700_000_000
        self.bridge._feed_kiss(kiss_frame(CMD_TIME, struct.pack(">I", 1_600_000_000)))
        self.assertEqual(self.synced_times, [])
        # Accept standard 4-byte UTC Unix timestamp (tz=None)
        self.bridge._feed_kiss(kiss_frame(CMD_TIME, struct.pack(">I", 1_795_900_000)))
        self.assertEqual(self.synced_times[-1], (1_795_900_000, None))
        # Accept 5-byte extended CMD_TIME with signed 15-min TZ offset (+12 = UTC+3, -20 = UTC-5)
        self.bridge._feed_kiss(kiss_frame(CMD_TIME, struct.pack(">Ib", 1_795_900_010, 12)))
        self.assertEqual(self.synced_times[-1], (1_795_900_010, 180))
        self.bridge._feed_kiss(kiss_frame(CMD_TIME, struct.pack(">Ib", 1_795_900_020, -20)))
        self.assertEqual(self.synced_times[-1], (1_795_900_020, -300))

    def test_ble_cts_current_time_parsing(self):
        # Bluetooth SIG 0x2A2B: 2026-12-06 18:20:45, Sunday (dow=7 -> Python wday=6)
        raw = struct.pack("<HBBBBBBBB", 2026, 12, 6, 18, 20, 45, 7, 0, 1)
        self.assertEqual(parse_cts_current_time(raw), (2026, 12, 6, 6, 18, 20, 45))
        # Reject short / invalid year payloads
        self.assertIsNone(parse_cts_current_time(b"\x01\x02"))
        self.assertIsNone(parse_cts_current_time(struct.pack("<HBBBBBB", 2010, 1, 1, 0, 0, 0, 1)))

        # Verify NimBLE bond secret store/recall & CTS pairing trigger on status=5
        self.assertTrue(self.bridge._irq(30, (1, b"k1", b"val1")))
        self.assertEqual(self.bridge._irq(29, (1, 0, b"k1")), b"val1")
        self.assertEqual(self.bridge._irq(29, (1, 0, b"")), b"val1")
        self.assertIsNone(self.bridge._irq(29, (1, 1, b"")))
        self.bridge._cts_val_handle = 42
        self.bridge._irq(16, (1, 42, 5))  # ATT_ERR_INSUFFICIENT_AUTHEN -> triggers gap_pair step 4
        self.assertEqual(self.bridge._cts_step, 4)
        self.bridge._irq(28, (1, True, False, True, 16))  # Encryption update -> retries read step 3
        self.assertEqual(self.bridge._cts_step, 3)

    def test_stop_when_ble_never_activated_skips_nimble_calls(self):
        # Regression test for GitHub Issue #1: calling gap_advertise(None) when ble.active() is
        # False panics ESP32-S3 NimBLE on boot when ble_on=False.
        br = RNodeBLEBridge(self.state)
        self.assertFalse(br._ble.active())
        br.stop()
        names = [c[0] for c in br._ble.calls]
        self.assertNotIn("gap_advertise", names)
        self.assertNotIn("gap_disconnect", names)
        self.assertNotIn("active", names)
        self.assertFalse(br._enabled)

        # When BLE IS active, stop() cleanly disables advertising and powers down the radio
        br.start()
        self.assertTrue(br._ble.active())
        br._ble.calls.clear()
        br.stop()
        names = [c[0] for c in br._ble.calls]
        self.assertIn("gap_advertise", names)
        self.assertIn("active", names)
        self.assertFalse(br._ble.active())

    def test_start_registers_irq_before_active_and_exposes_local_cts(self):
        # Regression test for GitHub Issues #2 & #3:
        # 1. irq() must be registered BEFORE active(True) so NimBLE load_irk() can read/save IRK.
        # 2. Local CTS (0x1805 / 0x2A2B) write updates _cts_raw cleanly for Android/GrapheneOS.
        br = RNodeBLEBridge(self.state)
        br.start()
        names = [c[0] for c in br._ble.calls]
        self.assertLess(names.index("irq"), names.index("active"))
        self.assertEqual(br._cts_local_handle, 3)

        # Writing Bluetooth SIG Current Time to local CTS characteristic queues _cts_raw
        raw = struct.pack("<HBBBBBBBB", 2026, 12, 12, 11, 45, 30, 6, 0, 1)
        br._ble._gatts_data[3] = raw
        br._irq(3, (1, 3))  # _IRQ_GATTS_WRITE
        self.assertEqual(br._cts_raw, raw)
        self.assertEqual(parse_cts_current_time(br._cts_raw), (2026, 12, 12, 5, 11, 45, 30))

        # Unencrypted CTS miss does NOT block post-encryption re-probe (iOS pairing flow),
        # while a post-encryption miss suppresses any further re-probing.
        br.on_local_time_sync = lambda *a: None
        br._conn = 1
        br._cts_svc = None
        br._encrypted = False
        br._cts_probed_enc = False
        br._cts_step = 0
        br._irq(10, (1, 0))  # _IRQ_GATTC_SERVICE_DONE while unencrypted
        self.assertFalse(br._cts_probed_enc)
        br._irq(28, (1, True, False, True, 16))  # Encrypted -> triggers 1 post-enc probe
        self.assertEqual(br._cts_step, 1)
        self.assertTrue(br._cts_probed_enc)
        br._cts_step = 0
        br._irq(10, (1, 0))  # Still missing after encryption -> no further retries
        br._irq(28, (1, True, False, True, 16))
        self.assertEqual(br._cts_step, 0)

    def test_save_bonds_preserves_local_irk(self):
        # Local IRK (sec_type=10) must never be evicted when >16 peer bond entries accumulate
        br = RNodeBLEBridge(self.state)
        br._bonds = [(10, b"irk", b"\x11" * 16)] + [
            (1, bytes([i]), bytes([i]) * 8) for i in range(20)
        ]
        # Redirect path temporarily via monkeypatch
        import radio.rnode_ble as ble_mod
        import tempfile, os
        orig = ble_mod._BONDS_PATH
        with tempfile.TemporaryDirectory() as td:
            ble_mod._BONDS_PATH = os.path.join(td, "ble_bonds.json")
            try:
                br._save_bonds()
                self.assertTrue(any(t == 10 and k == b"irk" for t, k, _ in br._bonds))
                self.assertEqual(len(br._bonds), 17)
            finally:
                ble_mod._BONDS_PATH = orig


if __name__ == "__main__":
    unittest.main()
