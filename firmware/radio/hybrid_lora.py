"""Hybrid LoRa interface: shares one SX1262 between local uP-reticulum and BLE RNode KISS.

Adds DIO1 hardware-IRQ gating in poll_loop() so the SPI bus stays completely idle
(zero SPI polling overhead) until SX1262 asserts DIO1 on a received frame.
"""

import gc
import time
from machine import Pin
from urns.interfaces.lora import LoRaInterface
from urns.log import log, LOG_DEBUG, LOG_ERROR, LOG_NOTICE

_REASM_TIMEOUT = 15


class HybridLoRaInterface(LoRaInterface):
    """Subclass of uP-reticulum's LoRaInterface that tees packets to RNodeBLEBridge."""

    def __init__(self, config, state, ble_bridge=None, loopback=True):
        self._state = state
        self._ble = ble_bridge
        self._loopback = loopback
        self._rx_pending = False
        self._low_power = False
        self._dio1_irq_pin = None
        self._rx_flag = None
        try:
            import uasyncio as asyncio
            if hasattr(asyncio, "ThreadSafeFlag"):
                self._rx_flag = asyncio.ThreadSafeFlag()
        except Exception:
            pass
        super().__init__(config)
        self._sync_state_params()
        if isinstance(self._lbt_rssi, (int, float)):
            self._state.noise_floor = int(self._lbt_rssi) - 6
            self._state.dirty = True
        self._setup_dio1_irq()

    def _on_dio1(self, pin=None):
        if getattr(self._modem, "_tx", False):
            return
        self._rx_pending = True
        if self._rx_flag is not None:
            self._rx_flag.set()

    def set_low_power(self, enabled):
        """Switch LoRa poll loop between active and deep-idle watchdog intervals."""
        self._low_power = bool(enabled)
        if not self._low_power and self._rx_flag is not None:
            self._rx_flag.set()

    def _setup_dio1_irq(self):
        try:
            # Hook into lora-sx126x's existing _radio_isr instead of replacing dio1.irq(),
            # so SyncModem.send() still wakes immediately on TX_DONE via irq_triggered().
            if (
                self._modem is not None
                and hasattr(self._modem, "set_irq_callback")
                and getattr(self._modem, "_dio1", None) is not None
            ):
                self._dio1_irq_pin = self._modem._dio1
                self._modem.set_irq_callback(self._on_dio1)
            else:
                self._dio1_irq_pin = Pin(self._dio1_pin, Pin.IN)
                self._dio1_irq_pin.irq(trigger=Pin.IRQ_RISING, handler=self._on_dio1)
        except Exception as e:
            print("DIO1 IRQ setup skipped:", e)
            self._dio1_irq_pin = None

    def attach_ble(self, ble_bridge):
        self._ble = ble_bridge

    def _sync_state_params(self):
        self._state.freq_khz = self._freq_khz
        self._state.bw = str(self._bw)
        self._state.sf = self._sf
        self._state.cr = self._coding_rate
        self._state.tx_power = self._tx_power
        self._state.lora_online = bool(self.online)
        self._state.dirty = True

    def process_incoming(self, data):
        """Called by LoRaInterface when a complete RNS packet arrives over the air."""
        rssi = getattr(self, "rssi", None)
        snr = getattr(self, "snr", None)
        self._state.record_rx(rssi, snr)

        # Port A: forward raw RNS packet to connected phone via BLE KISS
        if self._ble is not None:
            self._ble.send_rx_packet(data, rssi=rssi, snr=snr)

        # Port B: deliver into local uP-reticulum Transport (ping/alert identity)
        super().process_incoming(data)

    def process_outgoing(self, data):
        """Called by local uP-reticulum when the watch itself transmits."""
        self._state.record_tx()
        ok = super().process_outgoing(data)
        if self._loopback and self._ble is not None:
            self._ble.send_rx_packet(data, rssi=-30, snr=12.0)
        return ok

    def ble_tx(self, data):
        """Called by RNodeBLEBridge when the phone sends a KISS CMD_DATA packet."""
        self._state.record_tx()
        super().process_outgoing(data)
        if self._loopback:
            super().process_incoming(data)

    def _params_unchanged(self, params):
        """Return True if all provided LoRa params already match the active radio config."""
        if not params:
            return True
        if "freq_khz" in params and abs(float(params["freq_khz"]) - float(self._freq_khz)) >= 0.01:
            return False
        if "bw" in params:
            try:
                if abs(float(params["bw"]) - float(self._bw)) >= 0.01:
                    return False
            except ValueError:
                if str(params["bw"]) != str(self._bw):
                    return False
        if "sf" in params and int(params["sf"]) != int(self._sf):
            return False
        if "coding_rate" in params and int(params["coding_rate"]) != int(self._coding_rate):
            return False
        if "tx_power" in params and int(params["tx_power"]) != int(self._tx_power):
            return False
        return True

    def apply_rnode_config(self, params):
        """Apply live radio parameter updates requested by the phone over BLE KISS and persist."""
        if self._params_unchanged(params):
            return
        try:
            self.reconfigure(params)
        except Exception as e:
            print("LoRa reconfigure error:", e)
        self._sync_state_params()
        try:
            self._state.save_lora_params(
                self._freq_khz, self._bw, self._sf, self._coding_rate, self._tx_power
            )
        except Exception as e:
            print("LoRa pref save error:", e)

    async def poll_loop(self):
        """DIO1-gated RX loop: zero idle SPI & CPU wakeups until SX1262 asserts DIO1."""
        import uasyncio as asyncio

        if not self.online or self._dio1_irq_pin is None:
            return await super().poll_loop()

        log("LoRa DIO1-gated poll loop started for " + self.name, LOG_NOTICE)
        _last_gc = time.time()
        _last_wd = time.time()
        _wait_for_ms = getattr(asyncio, "wait_for_ms", None)

        while self.online:
            try:
                now = time.time()
                gc_period = 120 if self._low_power else 30
                if now - _last_gc >= gc_period:
                    gc.collect()
                    _last_gc = now

                if self._reasm_buf is not None and now - self._reasm_time > _REASM_TIMEOUT:
                    self._reasm_buf = None
                    self._reasm_seq = None

                # Only hit SPI when DIO1 fired/high, or on safety watchdog (30s asleep, 10s awake)
                wd_period = 30 if self._low_power else 10
                need_poll = self._rx_pending or (self._dio1_irq_pin.value() == 1) or (now - _last_wd >= wd_period)
                if need_poll:
                    self._rx_pending = False
                    _last_wd = now
                    self._acquire()
                    rx = self._modem.poll_recv()
                    self._release()

                    if rx is False:
                        log("LoRa modem stopped receiving, restarting", LOG_ERROR)
                        self._acquire()
                        self._modem.start_recv(continuous=True)
                        self._release()
                    elif rx and rx is not True:
                        if hasattr(rx, "rssi"):
                            self.rssi = rx.rssi
                        if hasattr(rx, "snr"):
                            # lora-sx126x reports rx.snr in 0.25 dB units (signed); convert to dB
                            self.snr = rx.snr / 4.0
                        if hasattr(rx, "valid_crc") and not rx.valid_crc:
                            log("LoRa CRC fail, discarding", LOG_DEBUG)
                        else:
                            pkt = self._rx_frame(bytes(rx))
                            if pkt is not None:
                                self.process_incoming(pkt)
                                gc.collect()
            except Exception as e:
                log("LoRa poll error: " + str(e), LOG_ERROR)

            if self._rx_pending or self._dio1_irq_pin.value() == 1:
                await asyncio.sleep_ms(0)
            elif self._rx_flag is not None and _wait_for_ms is not None:
                try:
                    await _wait_for_ms(self._rx_flag.wait(), 30_000 if self._low_power else 10_000)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep_ms(250 if self._low_power else 50)
