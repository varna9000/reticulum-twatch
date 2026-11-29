"""BLE Nordic UART Service (NUS) + RNode KISS bridge for ESP32-S3 MicroPython.

Compatible with Reticulum RNodeInterface over BLE (Sideband, Columba, ReticaMsgr, MeshChat).
"""

import struct
import bluetooth
import uasyncio as asyncio
from micropython import const

# Nordic UART Service UUIDs (standard RNode BLE)
_NUS_UUID = bluetooth.UUID("6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
_NUS_RX   = (bluetooth.UUID("6E400002-B5A3-F393-E0A9-E50E24DCCA9E"),
             bluetooth.FLAG_WRITE | bluetooth.FLAG_WRITE_NO_RESPONSE)
_NUS_TX   = (bluetooth.UUID("6E400003-B5A3-F393-E0A9-E50E24DCCA9E"),
             bluetooth.FLAG_NOTIFY)
_NUS_SVC  = (_NUS_UUID, (_NUS_TX, _NUS_RX))

# BLE IRQ events
_IRQ_CENTRAL_CONNECT    = const(1)
_IRQ_CENTRAL_DISCONNECT = const(2)
_IRQ_GATTS_WRITE        = const(3)
_IRQ_MTU_EXCHANGED      = const(21)
_IRQ_PASSKEY_ACTION     = const(31)

# KISS framing constants (matches RNode_Firmware Framing.h)
FEND  = const(0xC0)
FESC  = const(0xDB)
TFEND = const(0xDC)
TFESC = const(0xDD)

CMD_DATA        = const(0x00)
CMD_FREQUENCY   = const(0x01)
CMD_BANDWIDTH   = const(0x02)
CMD_TXPOWER     = const(0x03)
CMD_SF          = const(0x04)
CMD_CR          = const(0x05)
CMD_RADIO_STATE = const(0x06)
CMD_RADIO_LOCK  = const(0x07)
CMD_DETECT      = const(0x08)
CMD_LEAVE       = const(0x0A)
CMD_ST_ALOCK    = const(0x0B)
CMD_LT_ALOCK    = const(0x0C)
CMD_PROMISC     = const(0x0E)
CMD_READY       = const(0x0F)
CMD_STAT_RSSI   = const(0x23)
CMD_STAT_SNR    = const(0x24)
CMD_STAT_BAT    = const(0x27)
CMD_BLINK       = const(0x30)
CMD_RANDOM      = const(0x40)
CMD_PLATFORM    = const(0x48)
CMD_MCU         = const(0x49)
CMD_FW_VERSION  = const(0x50)
CMD_TIME        = const(0x81)

DETECT_REQ      = const(0x73)
DETECT_RESP     = const(0x46)
RADIO_STATE_OFF = const(0x00)
RADIO_STATE_ON  = const(0x01)

PLATFORM_ESP32  = const(0x80)
MCU_ESP32       = const(0x02)
FW_MAJ          = const(1)
FW_MIN          = const(74)
RSSI_OFFSET     = const(157)


def kiss_escape(data):
    out = bytearray()
    for b in data:
        if b == FEND:
            out.append(FESC)
            out.append(TFEND)
        elif b == FESC:
            out.append(FESC)
            out.append(TFESC)
        else:
            out.append(b)
    return bytes(out)


def kiss_frame(cmd, payload=b""):
    return bytes((FEND, cmd)) + kiss_escape(payload) + bytes((FEND,))


def _build_adv_payload(services, short_name="RNode TW"):
    # Flags: LE General Discoverable + BR/EDR Not Supported (3 bytes)
    p = bytearray(b"\x02\x01\x06")
    for uuid in services:
        b = bytes(uuid)
        if len(b) == 16:
            p.append(17)
            p.append(0x07)  # Complete List of 128-bit Service UUIDs (18 bytes)
            p.extend(b)
    # Fit Shortened Local Name (0x08) into remaining <=10 bytes (3 + 18 + 10 = 31 bytes max)
    if short_name:
        sb = short_name.encode("utf-8")[: max(0, 31 - len(p) - 2)]
        if sb:
            p.append(len(sb) + 1)
            p.append(0x08)  # Shortened Local Name
            p.extend(sb)
    return bytes(p)


def _build_scan_resp(name):
    nb = name.encode("utf-8")[:26]
    return bytes((len(nb) + 1, 0x09)) + nb


class RNodeBLEBridge:
    def __init__(self, state, name="RNode TWatch",
                 on_ble_tx=None, on_radio_config=None, on_time_sync=None):
        self.state = state
        self.name = name
        self.on_ble_tx = on_ble_tx
        self.on_radio_config = on_radio_config
        self.on_time_sync = on_time_sync

        self._ble = bluetooth.BLE()
        self._conn = None
        self._mtu = 23
        self._tx_handle = None
        self._rx_handle = None

        # Pending radio config staged by KISS commands before CMD_RADIO_STATE=ON
        self._pending_cfg = {}
        self.radio_state = RADIO_STATE_OFF

        # KISS RX state machine
        self._in_frame = False
        self._escape = False
        self._cmd = 0xFE
        self._frame_buf = bytearray()

        # Async queues (ISR -> event loop)
        self._rx_chunks = []
        self._tx_frames = []
        self._adv_pending = False
        self._low_power = False
        self._enabled = False
        self._adv_interval_us = 100_000
        self._evt_flag = asyncio.ThreadSafeFlag() if hasattr(asyncio, "ThreadSafeFlag") else None
        self._wake_cb = None

    def set_wake_callback(self, cb):
        """Register an ISR-safe wakeup callback for pairing PIN / urgent BLE events."""
        self._wake_cb = cb

    def _signal(self):
        if self._evt_flag is not None:
            self._evt_flag.set()

    def start(self):
        self._ble.active(True)
        try:
            self._ble.config(gap_name=self.name, mtu=512)
        except Exception:
            try:
                self._ble.config(gap_name=self.name)
            except Exception:
                pass
        try:
            # Enable bonding + MITM display-only for apps that require BLE pairing
            self._ble.config(bond=True, le_secure=True, mitm=False, io=0)
        except Exception:
            pass

        self._ble.irq(self._irq)
        ((self._tx_handle, self._rx_handle),) = self._ble.gatts_register_services((_NUS_SVC,))
        try:
            self._ble.gatts_set_buffer(self._rx_handle, 512, True)
            self._ble.gatts_set_buffer(self._tx_handle, 512, False)
        except Exception:
            pass

        self._enabled = True
        self._start_advertising()
        self._signal()

    def stop(self):
        """Completely power down ESP32-S3 BLE controller & radio (0 mA, enables lightsleep)."""
        self._enabled = False
        self._adv_pending = False
        if self._conn is not None:
            try:
                self._ble.gap_disconnect(self._conn)
            except Exception:
                pass
            self._conn = None
        try:
            self._ble.gap_advertise(None)
        except Exception:
            pass
        try:
            self._ble.active(False)
        except Exception:
            pass
        self.radio_state = RADIO_STATE_OFF
        self.state.ble_connected = False
        self.state.ble_radio_on = False
        self.state.pairing_pin = None
        self.state.dirty = True
        self._tx_frames.clear()
        self._rx_chunks.clear()
        self._signal()
        print("BLE STOPPED (radio off)")

    def set_enabled(self, enabled):
        if enabled:
            if not self._enabled:
                self.start()
        else:
            if self._enabled:
                self.stop()

    def _start_advertising(self):
        if not self._enabled:
            return
        adv = _build_adv_payload((_NUS_UUID,), short_name=self.name[:8])
        resp = _build_scan_resp(self.name)
        self._ble.gap_advertise(self._adv_interval_us, adv_data=adv, resp_data=resp)
        print("BLE ADVERTISING:", self.name, "int=%dms" % (self._adv_interval_us // 1000))

    def set_low_power(self, enabled):
        """Slow BLE advertising to 1000 ms while asleep (100 ms when awake) if disconnected."""
        self._low_power = bool(enabled)
        new_int = 1_000_000 if self._low_power else 100_000
        if new_int != self._adv_interval_us:
            self._adv_interval_us = new_int
            if self._enabled and self._conn is None:
                self._adv_pending = True
                self._signal()

    def _irq(self, event, data):
        if event == _IRQ_CENTRAL_CONNECT:
            conn_handle, addr_type, addr = data
            self._conn = conn_handle
            self._mtu = 23
            self.state.ble_connected = True
            self.state.pairing_pin = None
            self.state.dirty = True
            self._signal()
            print("BLE CONNECT handle=%d" % conn_handle)
        elif event == _IRQ_CENTRAL_DISCONNECT:
            conn_handle, _, _ = data
            print("BLE DISCONNECT handle=%d" % conn_handle)
            self._conn = None
            self.radio_state = RADIO_STATE_OFF
            self.state.ble_connected = False
            self.state.ble_radio_on = False
            self.state.pairing_pin = None
            self.state.dirty = True
            self._tx_frames.clear()
            self._adv_pending = True
            self._signal()
        elif event == _IRQ_GATTS_WRITE:
            conn_handle, value_handle = data
            if value_handle == self._rx_handle:
                chunk = self._ble.gatts_read(self._rx_handle)
                if chunk:
                    self._rx_chunks.append(bytes(chunk))
                    self._signal()
        elif event == _IRQ_MTU_EXCHANGED:
            _, mtu = data
            if mtu and mtu > 23:
                self._mtu = mtu
        elif event == _IRQ_PASSKEY_ACTION:
            conn_handle, action, passkey = data
            if action == 2:  # _PASSKEY_ACTION_DISPLAY
                self.state.pairing_pin = passkey
                self.state.dirty = True
                self.state.wake_requested = True
                if self._wake_cb is not None:
                    self._wake_cb()
            elif action == 4:  # _PASSKEY_ACTION_NUMERIC_COMPARISON
                self.state.pairing_pin = passkey
                self.state.dirty = True
                self.state.wake_requested = True
                if self._wake_cb is not None:
                    self._wake_cb()
                try:
                    self._ble.gap_passkey(conn_handle, action, 1)
                except Exception:
                    pass

    def queue_frame(self, frame_bytes):
        if self._conn is not None:
            if len(self._tx_frames) < 24:
                self._tx_frames.append(frame_bytes)
                self._signal()

    def send_rx_packet(self, pkt, rssi=None, snr=None):
        """Forward a received LoRa RNS packet to the connected phone over BLE KISS."""
        if self._conn is None or self.radio_state != RADIO_STATE_ON:
            return
        if rssi is not None:
            val = max(0, min(255, int(rssi) + RSSI_OFFSET))
            self.queue_frame(kiss_frame(CMD_STAT_RSSI, bytes((val,))))
        if snr is not None:
            sval = max(-128, min(127, int(snr * 4))) & 0xFF
            self.queue_frame(kiss_frame(CMD_STAT_SNR, bytes((sval,))))
        self.queue_frame(kiss_frame(CMD_DATA, pkt))

    def send_battery_stat(self):
        if self._conn is None:
            return
        # RNode CMD_STAT_BAT: byte 0 = state (0x01=discharging, 0x02=charging, 0x03=charged), byte 1 = pct
        st = 0x02 if self.state.charging else 0x01
        if self.state.bat_pct >= 99 and self.state.charging:
            st = 0x03
        self.queue_frame(kiss_frame(CMD_STAT_BAT, bytes((st, self.state.bat_pct & 0xFF))))

    def _feed_kiss(self, data):
        for b in data:
            if b == FEND:
                if self._in_frame and self._cmd != 0xFE:
                    self._dispatch_kiss(self._cmd, bytes(self._frame_buf))
                self._in_frame = True
                self._escape = False
                self._cmd = 0xFE
                self._frame_buf = bytearray()
            elif self._in_frame:
                if self._cmd == 0xFE:
                    self._cmd = b
                elif b == FESC:
                    self._escape = True
                else:
                    if self._escape:
                        if b == TFEND:
                            b = FEND
                        elif b == TFESC:
                            b = FESC
                        self._escape = False
                    if len(self._frame_buf) < 600:
                        self._frame_buf.append(b)

    def _dispatch_kiss(self, cmd, payload):
        if cmd == CMD_DETECT:
            if payload and payload[0] == DETECT_REQ:
                self.queue_frame(kiss_frame(CMD_DETECT, bytes((DETECT_RESP,))))
        elif cmd == CMD_FW_VERSION:
            self.queue_frame(kiss_frame(CMD_FW_VERSION, bytes((FW_MAJ, FW_MIN))))
        elif cmd == CMD_PLATFORM:
            self.queue_frame(kiss_frame(CMD_PLATFORM, bytes((PLATFORM_ESP32,))))
        elif cmd == CMD_MCU:
            self.queue_frame(kiss_frame(CMD_MCU, bytes((MCU_ESP32,))))
        elif cmd == CMD_READY:
            self.queue_frame(kiss_frame(CMD_READY, b"\x01"))
        elif cmd == CMD_FREQUENCY and len(payload) == 4:
            freq_hz = struct.unpack(">I", payload)[0]
            if freq_hz > 0:
                self._pending_cfg["freq_khz"] = freq_hz / 1000.0
                self.queue_frame(kiss_frame(CMD_FREQUENCY, payload))
            else:
                cur = int(self.state.freq_khz * 1000)
                self.queue_frame(kiss_frame(CMD_FREQUENCY, struct.pack(">I", cur)))
        elif cmd == CMD_BANDWIDTH and len(payload) == 4:
            bw_hz = struct.unpack(">I", payload)[0]
            if bw_hz > 0:
                self._pending_cfg["bw"] = str(bw_hz // 1000) if bw_hz % 1000 == 0 else str(bw_hz / 1000.0)
                self.queue_frame(kiss_frame(CMD_BANDWIDTH, payload))
            else:
                cur = int(float(self.state.bw) * 1000)
                self.queue_frame(kiss_frame(CMD_BANDWIDTH, struct.pack(">I", cur)))
        elif cmd == CMD_TXPOWER and len(payload) >= 1:
            txp = payload[0]
            if txp != 0xFF:
                if txp > 127:
                    txp -= 256
                self._pending_cfg["tx_power"] = max(-9, min(22, txp))
            self.queue_frame(kiss_frame(CMD_TXPOWER, bytes((self._pending_cfg.get("tx_power", self.state.tx_power) & 0xFF,))))
        elif cmd == CMD_SF and len(payload) >= 1:
            sf = payload[0]
            if 5 <= sf <= 12:
                self._pending_cfg["sf"] = sf
            self.queue_frame(kiss_frame(CMD_SF, bytes((self._pending_cfg.get("sf", self.state.sf),))))
        elif cmd == CMD_CR and len(payload) >= 1:
            cr = payload[0]
            if 5 <= cr <= 8:
                self._pending_cfg["coding_rate"] = cr
            self.queue_frame(kiss_frame(CMD_CR, bytes((self._pending_cfg.get("coding_rate", self.state.cr),))))
        elif cmd == CMD_RADIO_STATE and len(payload) >= 1:
            st = payload[0]
            if st == RADIO_STATE_ON:
                self.radio_state = RADIO_STATE_ON
                self.state.ble_radio_on = True
                if self._pending_cfg and self.on_radio_config:
                    self.on_radio_config(dict(self._pending_cfg))
                    self._pending_cfg.clear()
                self.queue_frame(kiss_frame(CMD_RADIO_STATE, bytes((RADIO_STATE_ON,))))
                self.send_battery_stat()
            else:
                self.radio_state = RADIO_STATE_OFF
                self.state.ble_radio_on = False
                self.queue_frame(kiss_frame(CMD_RADIO_STATE, bytes((RADIO_STATE_OFF,))))
            self.state.dirty = True
        elif cmd == CMD_LEAVE:
            self.radio_state = RADIO_STATE_OFF
            self.state.ble_radio_on = False
            self.state.dirty = True
        elif cmd == CMD_DATA and payload:
            if self.on_ble_tx:
                self.on_ble_tx(payload)
            self.queue_frame(kiss_frame(CMD_READY, b"\x01"))
        elif cmd == CMD_RANDOM:
            import os
            self.queue_frame(kiss_frame(CMD_RANDOM, os.urandom(1)))
        elif cmd == CMD_TIME and len(payload) in (4, 5):
            ts = struct.unpack(">I", payload[:4])[0]
            tz_min = None
            if len(payload) == 5:
                tz_q15 = struct.unpack(">b", payload[4:5])[0]
                if -48 <= tz_q15 <= 56:  # UTC-12:00 .. UTC+14:00 in 15-min steps
                    tz_min = tz_q15 * 15
            if self.on_time_sync and ts > 1_700_000_000:
                self.on_time_sync(ts, tz_min)

    async def run(self):
        """Event-driven async pump: sleeps with zero polling until BLE IRQ or TX queue fires."""
        _wait_for_ms = getattr(asyncio, "wait_for_ms", None)
        while True:
            if not self._enabled:
                if self._evt_flag is not None and _wait_for_ms is not None:
                    try:
                        await _wait_for_ms(self._evt_flag.wait(), 30_000)
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep_ms(500)
                continue

            if self._adv_pending:
                self._adv_pending = False
                try:
                    self._start_advertising()
                except Exception:
                    pass

            while self._rx_chunks:
                chunk = self._rx_chunks.pop(0)
                self._feed_kiss(chunk)

            if self._conn is not None and self._tx_frames:
                frame = self._tx_frames.pop(0)
                max_chunk = max(20, min(self._mtu - 3, 240))
                for i in range(0, len(frame), max_chunk):
                    if self._conn is None:
                        break
                    try:
                        self._ble.gatts_notify(self._conn, self._tx_handle, frame[i:i + max_chunk])
                    except OSError:
                        await asyncio.sleep_ms(15)
                        try:
                            if self._conn is not None:
                                self._ble.gatts_notify(self._conn, self._tx_handle, frame[i:i + max_chunk])
                        except OSError:
                            break
                    if i + max_chunk < len(frame):
                        await asyncio.sleep_ms(8)
                continue

            if self._adv_pending or self._rx_chunks or (self._conn is not None and self._tx_frames):
                await asyncio.sleep_ms(0)
            elif self._evt_flag is not None and _wait_for_ms is not None:
                try:
                    await _wait_for_ms(self._evt_flag.wait(), 10_000 if self._low_power else 2_000)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep_ms(25 if self._conn is not None else 250)
