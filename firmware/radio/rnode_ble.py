"""BLE Nordic UART Service (NUS) + RNode KISS bridge for ESP32-S3 MicroPython.

Compatible with Reticulum RNodeInterface over BLE (Sideband, Columba, ReticaMsgr, MeshChat).
"""

import binascii
import json
import struct
import time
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

# Standard Bluetooth Current Time Service (0x1805 / 0x2A2B)
# - Client role: auto-reads from iOS & CTS-enabled phones
# - Server role: allows Android/GrapheneOS tools (nRF Connect, Gadgetbridge, scripts) to write local time
_CTS_SVC_UUID   = bluetooth.UUID(0x1805)
_CTS_TIME_UUID  = bluetooth.UUID(0x2A2B)
_CTS_FLAG_READ  = getattr(bluetooth, "FLAG_READ", 0x0002)
_CTS_LOCAL_CHAR = (_CTS_TIME_UUID, _CTS_FLAG_READ | bluetooth.FLAG_WRITE | bluetooth.FLAG_WRITE_NO_RESPONSE)
_CTS_LOCAL_SVC  = (_CTS_SVC_UUID, (_CTS_LOCAL_CHAR,))

# BLE IRQ events
_IRQ_CENTRAL_CONNECT             = const(1)
_IRQ_CENTRAL_DISCONNECT          = const(2)
_IRQ_GATTS_WRITE                 = const(3)
_IRQ_GATTC_SERVICE_RESULT        = const(9)
_IRQ_GATTC_SERVICE_DONE          = const(10)
_IRQ_GATTC_CHARACTERISTIC_RESULT = const(11)
_IRQ_GATTC_CHARACTERISTIC_DONE   = const(12)
_IRQ_GATTC_READ_RESULT           = const(15)
_IRQ_GATTC_READ_DONE             = const(16)
_IRQ_MTU_EXCHANGED               = const(21)
_IRQ_ENCRYPTION_UPDATE           = const(28)
_IRQ_GET_SECRET                  = const(29)
_IRQ_SET_SECRET                  = const(30)
_IRQ_PASSKEY_ACTION              = const(31)

_BONDS_PATH = "/rns/ble_bonds.json"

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


def parse_cts_current_time(raw):
    """Parse Bluetooth SIG Current Time (0x2A2B, >=7 bytes) -> (yr, mo, dy, wday, hr, mn, sc) or None.

    Returns local wall-clock time directly as provided by the phone's CTS server.
    """
    if not raw or len(raw) < 7:
        return None
    yr, mo, dy, hr, mn, sc = struct.unpack("<HBBBBB", raw[:7])
    dow = raw[7] if len(raw) >= 8 else 0
    # Bluetooth SIG: 1=Mon..7=Sun, 0=unknown -> Python/MicroPython: 0=Mon..6=Sun
    wday = (dow - 1) if 1 <= dow <= 7 else 0
    if not (2024 <= yr <= 2099 and 1 <= mo <= 12 and 1 <= dy <= 31 and 0 <= hr <= 23 and 0 <= mn <= 59 and 0 <= sc <= 59):
        return None
    return (yr, mo, dy, wday, hr, mn, sc)


class RNodeBLEBridge:
    def __init__(self, state, name="RNode TWatch",
                 on_ble_tx=None, on_radio_config=None, on_time_sync=None,
                 on_local_time_sync=None):
        self.state = state
        self.name = name
        self.on_ble_tx = on_ble_tx
        self.on_radio_config = on_radio_config
        self.on_time_sync = on_time_sync
        self.on_local_time_sync = on_local_time_sync

        self._ble = bluetooth.BLE()
        self._conn = None
        self._mtu = 23
        self._tx_handle = None
        self._rx_handle = None
        self._cts_local_handle = None

        # BLE Current Time Service (0x1805 / 0x2A2B) client discovery state
        self._cts_step = 0       # 0=idle, 1=discover_svc, 2=discover_char, 3=read, 4=pair
        self._cts_ready_ms = 0
        self._cts_svc = None     # (start_handle, end_handle)
        self._cts_val_handle = None
        self._cts_raw = None
        self._cts_retry_on_enc = False
        self._cts_paired_tried = False
        self._cts_probed_enc = False
        self._encrypted = False

        # Persistent NimBLE bonding secrets: list of (sec_type:int, key:bytes, val:bytes)
        self._bonds = []
        self._bonds_dirty = False
        self._load_bonds()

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
        self._conn_params_low = None
        self._conn_pm_ready_ms = 0
        self._evt_flag = asyncio.ThreadSafeFlag() if hasattr(asyncio, "ThreadSafeFlag") else None
        self._wake_cb = None

    def set_wake_callback(self, cb):
        """Register an ISR-safe wakeup callback for pairing PIN / urgent BLE events."""
        self._wake_cb = cb

    def _signal(self):
        if self._evt_flag is not None:
            self._evt_flag.set()

    def _load_bonds(self):
        self._bonds = []
        try:
            with open(_BONDS_PATH, "r") as f:
                items = json.load(f)
            for it in items:
                self._bonds.append((
                    int(it[0]),
                    binascii.unhexlify(it[1]),
                    binascii.unhexlify(it[2]),
                ))
        except Exception:
            pass

    def _save_bonds(self):
        self._bonds_dirty = False
        try:
            # Always keep local IRK (sec_type == 10) plus the 16 most recent peer secrets
            irks = [b for b in self._bonds if b[0] == 10]
            peers = [b for b in self._bonds if b[0] != 10][-16:]
            keep = irks + peers
            self._bonds = keep
            items = [
                [t, binascii.hexlify(k).decode("ascii"), binascii.hexlify(v).decode("ascii")]
                for (t, k, v) in keep
            ]
            with open(_BONDS_PATH, "w") as f:
                json.dump(items, f)
        except Exception:
            pass

    def start(self):
        # Register IRQ handler BEFORE active(True) so NimBLE's sync_cb()/load_irk()
        # can read & persist our IRK via _IRQ_GET_SECRET/_IRQ_SET_SECRET on boot.
        self._ble.irq(self._irq)
        self._ble.active(True)
        if self._bonds_dirty:
            self._save_bonds()
        try:
            self._ble.config(gap_name=self.name, mtu=512)
        except Exception:
            try:
                self._ble.config(gap_name=self.name)
            except Exception:
                pass
        try:
            # Enable Just-Works LE Secure bonding (io=3 NoInputNoOutput) so iOS pairs with 1 tap & unlocks CTS
            self._ble.config(bond=True, le_secure=True, mitm=False, io=3)
        except Exception:
            pass

        handles = self._ble.gatts_register_services((_NUS_SVC, _CTS_LOCAL_SVC))
        self._tx_handle, self._rx_handle = handles[0]
        self._cts_local_handle = handles[1][0] if len(handles) > 1 and handles[1] else None
        # Re-apply gap_name AFTER gatts_register_services() because NimBLE's ble_svc_gap_init()
        # resets the GATT Device Name (0x2A00) back to "MPY ESP32" (which iOS caches on bonding).
        try:
            self._ble.config(gap_name=self.name)
        except Exception:
            pass
        try:
            self._ble.gatts_set_buffer(self._rx_handle, 512, True)
            self._ble.gatts_set_buffer(self._tx_handle, 512, False)
            if self._cts_local_handle is not None:
                self._ble.gatts_set_buffer(self._cts_local_handle, 16, False)
        except Exception:
            pass

        self._enabled = True
        self._start_advertising()
        self._signal()

    def stop(self):
        """Completely power down ESP32-S3 BLE controller & radio (0 mA, enables lightsleep)."""
        self._enabled = False
        self._adv_pending = False
        # Guard NimBLE calls on active(): calling gap_advertise(None) when NimBLE was never
        # activated on this boot panics ESP32-S3 (NULL ble_hs_lock mutex in mp_bluetooth_gap_advertise_stop).
        was_active = False
        try:
            was_active = bool(self._ble.active())
        except Exception:
            was_active = False
        if was_active:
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
        else:
            self._conn = None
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
        """Slow BLE advertising (1500 ms) & connection interval (60-100 ms, latency 4) while asleep."""
        lp = bool(enabled)
        changed = (lp != self._low_power)
        self._low_power = lp
        new_int = 1_500_000 if self._low_power else 100_000
        if new_int != self._adv_interval_us:
            self._adv_interval_us = new_int
            if self._enabled and self._conn is None:
                self._adv_pending = True
                self._signal()
        if changed and self._enabled and self._conn is not None:
            self._signal()

    def _apply_conn_params(self, low_power):
        if self._conn is None:
            return
        try:
            import esp32
            upd = getattr(esp32, "ble_update_conn_params", None)
            if upd is not None:
                if low_power:
                    # iOS Accessory Design Guidelines compliant low-power params:
                    # 60..100 ms interval, slave latency 4 (~400-500 ms idle radio wake), 4000 ms timeout
                    rc = upd(self._conn, 60, 100, 4, 4000)
                else:
                    # Responsive active params when screen is ON
                    rc = upd(self._conn, 30, 45, 0, 4000)
                if rc == 0:
                    self._conn_params_low = low_power
                    print("BLE conn params -> %s" % ("LP 60-100ms lat=4" if low_power else "FAST 30-45ms"))
        except Exception:
            pass

    def _irq(self, event, data):
        if event == _IRQ_CENTRAL_CONNECT:
            conn_handle, addr_type, addr = data
            self._conn = conn_handle
            self._mtu = 23
            self._cts_svc = None
            self._cts_val_handle = None
            self._cts_raw = None
            self._cts_retry_on_enc = False
            self._cts_paired_tried = False
            self._cts_probed_enc = False
            self._encrypted = False
            self._cts_step = 1 if self.on_local_time_sync is not None else 0
            # Let RNode GATT discovery, MTU=512, and initial KISS config finish first
            self._cts_ready_ms = time.ticks_add(time.ticks_ms(), 4500)
            self._conn_params_low = None
            self._conn_pm_ready_ms = time.ticks_add(time.ticks_ms(), 6000)
            self.state.ble_connected = True
            self.state.pairing_pin = None
            self.state.dirty = True
            self._signal()
            print("BLE CONNECT handle=%d" % conn_handle)
        elif event == _IRQ_CENTRAL_DISCONNECT:
            conn_handle, _, _ = data
            print("BLE DISCONNECT handle=%d" % conn_handle)
            self._conn = None
            self._conn_params_low = None
            self._cts_step = 0
            self._cts_svc = None
            self._cts_val_handle = None
            self._cts_raw = None
            self._cts_retry_on_enc = False
            self._cts_probed_enc = False
            self._encrypted = False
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
            elif self._cts_local_handle is not None and value_handle == self._cts_local_handle:
                raw_cts = self._ble.gatts_read(self._cts_local_handle)
                if raw_cts:
                    self._cts_raw = bytes(raw_cts)
                    self._signal()
        elif event == _IRQ_GATTC_SERVICE_RESULT:
            conn_handle, start_handle, end_handle, uuid = data
            if conn_handle == self._conn and uuid == _CTS_SVC_UUID:
                self._cts_svc = (start_handle, end_handle)
        elif event == _IRQ_GATTC_SERVICE_DONE:
            conn_handle, status = data
            if conn_handle == self._conn:
                if self._cts_svc is not None:
                    self._cts_step = 2
                    self._signal()
                else:
                    if self._encrypted:
                        self._cts_probed_enc = True
                    print("BLE CTS: peer has no 0x1805 service (use GPS SYNC, CTS write, or KISS CMD_TIME)")
        elif event == _IRQ_GATTC_CHARACTERISTIC_RESULT:
            conn_handle, def_handle, value_handle, properties, uuid = data
            if conn_handle == self._conn and uuid == _CTS_TIME_UUID:
                self._cts_val_handle = value_handle
        elif event == _IRQ_GATTC_CHARACTERISTIC_DONE:
            conn_handle, status = data
            if conn_handle == self._conn and self._cts_val_handle is not None:
                self._cts_step = 3
                self._signal()
        elif event == _IRQ_GATTC_READ_RESULT:
            conn_handle, value_handle, char_data = data
            if conn_handle == self._conn and value_handle == self._cts_val_handle:
                self._cts_raw = bytes(char_data)
                self._signal()
        elif event == _IRQ_GATTC_READ_DONE:
            conn_handle, value_handle, status = data
            if conn_handle == self._conn and value_handle == self._cts_val_handle and status != 0:
                print("BLE CTS read status=%d (requesting pair/encrypt)" % status)
                self._cts_retry_on_enc = True
                if not self._cts_paired_tried:
                    self._cts_paired_tried = True
                    self._cts_step = 4  # Initiate gap_pair() from main loop so iOS unlocks CTS
                    self._signal()
        elif event == _IRQ_ENCRYPTION_UPDATE:
            conn_handle, encrypted, authenticated, bonded, key_size = data
            print("BLE ENC conn=%d enc=%s bond=%s" % (conn_handle, encrypted, bonded))
            if conn_handle == self._conn:
                self._encrypted = bool(encrypted)
                if encrypted:
                    if self._cts_retry_on_enc and self._cts_val_handle is not None:
                        self._cts_retry_on_enc = False
                        self._cts_step = 3
                        self._signal()
                    elif not self._cts_probed_enc and self._cts_svc is None and self.on_local_time_sync is not None:
                        self._cts_probed_enc = True
                        self._cts_step = 1
                        self._cts_ready_ms = time.ticks_add(time.ticks_ms(), 1500)
                        self._signal()
                else:
                    print("BLE ENC failed (stale bond? forget & re-pair on phone)")
        elif event == _IRQ_GET_SECRET:
            sec_type, index, key = data
            key_b = bytes(key) if key else b""
            if key_b:
                for t, k, v in self._bonds:
                    if t == sec_type and k == key_b:
                        return v
                return None
            idx = 0
            for t, k, v in self._bonds:
                if t == sec_type:
                    if idx == index:
                        return v
                    idx += 1
            return None
        elif event == _IRQ_SET_SECRET:
            sec_type, key, value = data
            key_b = bytes(key)
            for i, (t, k, _) in enumerate(self._bonds):
                if t == sec_type and k == key_b:
                    self._bonds.pop(i)
                    break
            if value is not None:
                self._bonds.append((sec_type, key_b, bytes(value)))
            self._bonds_dirty = True
            self._signal()
            return True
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
            # Reference RNodeInterface reads CMD_STAT_RSSI/SNR as raw single bytes (no KISS unescape)
            if val in (FEND, FESC):
                val -= 1
            self.queue_frame(kiss_frame(CMD_STAT_RSSI, bytes((val,))))
        if snr is not None:
            sval = max(-128, min(127, int(snr * 4))) & 0xFF
            if sval in (FEND, FESC):
                sval -= 1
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
                # Keep fast BLE conn params briefly so initial phone announces finish before LP switch
                pm_min = time.ticks_add(time.ticks_ms(), 2500)
                if time.ticks_diff(pm_min, self._conn_pm_ready_ms) > 0:
                    self._conn_pm_ready_ms = pm_min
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

            # Persist updated NimBLE bond secrets safely outside IRQ context
            if self._bonds_dirty:
                self._save_bonds()

            # Process BLE Current Time Service (0x1805 / 0x2A2B) auto-sync from phone
            if self._cts_raw is not None:
                raw_cts = self._cts_raw
                self._cts_raw = None
                dt = parse_cts_current_time(raw_cts)
                if dt is not None and self.on_local_time_sync is not None:
                    self.on_local_time_sync(*dt)
            elif self._conn is not None and self._cts_step:
                step = self._cts_step
                if step == 1 and time.ticks_diff(self._cts_ready_ms, time.ticks_ms()) > 0:
                    step = 0  # Non-blocking delay so RNode CMD_DETECT handshake stays instant
                if step:
                    self._cts_step = 0
                    try:
                        if step == 1:
                            self._ble.gattc_discover_services(self._conn, _CTS_SVC_UUID)
                        elif step == 2 and self._cts_svc is not None:
                            s_h, e_h = self._cts_svc
                            self._ble.gattc_discover_characteristics(self._conn, s_h, e_h, _CTS_TIME_UUID)
                        elif step == 3 and self._cts_val_handle is not None:
                            self._ble.gattc_read(self._conn, self._cts_val_handle)
                        elif step == 4 and hasattr(self._ble, "gap_pair"):
                            self._ble.gap_pair(self._conn)
                    except Exception as e:
                        print("BLE CTS step %d err:" % step, e)

            if self._conn is not None and self._tx_frames:
                frame = self._tx_frames.pop(0)
                max_chunk = max(20, min(self._mtu - 3, 244))
                for i in range(0, len(frame), max_chunk):
                    if self._conn is None:
                        break
                    chunk = frame[i:i + max_chunk]
                    sent = False
                    last_err = None
                    for attempt in range(6):
                        if self._conn is None:
                            break
                        try:
                            self._ble.gatts_notify(self._conn, self._tx_handle, chunk)
                            sent = True
                            break
                        except OSError as e:
                            last_err = e
                            await asyncio.sleep_ms(20 + attempt * 15)
                    if not sent:
                        if self._conn is not None:
                            print("BLE notify drop off=%d/%d err=%s" % (i, len(frame), last_err))
                        break
                    if i + max_chunk < len(frame):
                        await asyncio.sleep_ms(8)
                continue

            # Negotiate low-power BLE connection interval after handshake & CTS settle
            if (
                self._conn is not None
                and self._conn_params_low != self._low_power
                and time.ticks_diff(time.ticks_ms(), self._conn_pm_ready_ms) >= 0
            ):
                self._apply_conn_params(self._low_power)

            if (
                self._adv_pending
                or self._rx_chunks
                or self._cts_raw is not None
                or self._cts_step > 1
                or (self._conn is not None and self._tx_frames)
            ):
                await asyncio.sleep_ms(0)
            elif self._evt_flag is not None and _wait_for_ms is not None:
                try:
                    pm_wait = (
                        self._conn is not None
                        and self._conn_params_low != self._low_power
                        and time.ticks_diff(self._conn_pm_ready_ms, time.ticks_ms()) > 0
                    )
                    wait_ms = (
                        300 if (self._conn is not None and self._cts_step == 1)
                        else (1_000 if pm_wait else (10_000 if self._low_power else 2_000))
                    )
                    await _wait_for_ms(self._evt_flag.wait(), wait_ms)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep_ms(25 if self._conn is not None else 250)
