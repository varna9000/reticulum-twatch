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
        self._dio1_irq_pin = None
        super().__init__(config)
        self._sync_state_params()
        if isinstance(self._lbt_rssi, (int, float)):
            self._state.noise_floor = int(self._lbt_rssi) - 6
            self._state.dirty = True
        self._setup_dio1_irq()

    def _on_dio1(self, pin):
        self._rx_pending = True

    def _setup_dio1_irq(self):
        try:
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

    def apply_rnode_config(self, params):
        """Apply live radio parameter updates requested by the phone over BLE KISS and persist."""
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
        """DIO1-gated RX loop: avoids idle SPI transactions until SX1262 signals DIO1."""
        import uasyncio as asyncio

        if not self.online or self._dio1_irq_pin is None:
            return await super().poll_loop()

        log("LoRa DIO1-gated poll loop started for " + self.name, LOG_NOTICE)
        _last_gc = time.time()
        _last_wd = time.time()

        while self.online:
            try:
                now = time.time()
                if now - _last_gc >= 30:
                    gc.collect()
                    _last_gc = now

                if self._reasm_buf is not None and now - self._reasm_time > _REASM_TIMEOUT:
                    self._reasm_buf = None
                    self._reasm_seq = None

                # Only hit SPI when DIO1 fired/high, or every 10 s as a safety watchdog
                need_poll = self._rx_pending or (self._dio1_irq_pin.value() == 1) or (now - _last_wd >= 10)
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
                            self.snr = rx.snr
                        if hasattr(rx, "valid_crc") and not rx.valid_crc:
                            log("LoRa CRC fail, discarding", LOG_DEBUG)
                        else:
                            pkt = self._rx_frame(bytes(rx))
                            if pkt is not None:
                                self.process_incoming(pkt)
                                gc.collect()
            except Exception as e:
                log("LoRa poll error: " + str(e), LOG_ERROR)

            await asyncio.sleep_ms(50)
