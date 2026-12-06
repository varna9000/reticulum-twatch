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
bt.FLAG_WRITE = 1
bt.FLAG_WRITE_NO_RESPONSE = 2
bt.FLAG_NOTIFY = 4
class _FakeBLE:
    def active(self, *a): pass
    def config(self, **kw): pass
    def irq(self, cb): pass
    def gatts_register_services(self, svcs): return ((1, 2),)
    def gatts_set_buffer(self, *a): pass
    def gap_advertise(self, *a, **kw): pass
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


if __name__ == "__main__":
    unittest.main()
