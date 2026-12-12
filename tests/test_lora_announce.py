"""Host-side unit tests for HybridLoRaInterface DIO1 callback chaining and manual announce toast."""

import sys
import time
import types
import unittest

if not hasattr(time, "ticks_ms"):
    time.ticks_ms = lambda: int(time.monotonic() * 1000)
    time.ticks_add = lambda a, b: a + b
    time.ticks_diff = lambda a, b: a - b


class _DummyFlag:
    def __init__(self):
        self.sets = 0

    def set(self):
        self.sets += 1


class _DummyPin:
    IN = 0
    IRQ_RISING = 1

    def __init__(self, pin_no, mode=None):
        self.pin_no = pin_no
        self.irq_calls = []

    def irq(self, trigger=None, handler=None):
        self.irq_calls.append((trigger, handler))


class _DummyModem:
    def __init__(self, dio1):
        self._dio1 = dio1
        self._tx = False
        self._cb = None

    def set_irq_callback(self, cb):
        self._cb = cb

    def fire_isr(self):
        if self._cb is not None:
            self._cb()


class _FakeLoRaBase:
    def __init__(self, cfg):
        self._freq_khz = cfg.get("freq_khz", 868800)
        self._bw = cfg.get("bw", "125")
        self._sf = cfg.get("sf", 8)
        self._coding_rate = cfg.get("coding_rate", 5)
        self._tx_power = cfg.get("tx_power", 14)
        self._dio1_pin = cfg.get("dio1_pin", 14)
        self._lbt_rssi = -100
        self.online = True
        self._modem = cfg["_modem"]


class TestLoraAnnounce(unittest.TestCase):
    def test_hybrid_lora_chains_modem_irq_callback_without_replacing_pin_irq(self):
        # Provide lightweight module stubs isolated to this test
        saved = {}
        for mod_name in (
            "machine",
            "uasyncio",
            "urns",
            "urns.interfaces",
            "urns.interfaces.lora",
            "urns.log",
            "radio.hybrid_lora",
        ):
            saved[mod_name] = sys.modules.get(mod_name)

        try:
            m_machine = types.ModuleType("machine")
            m_machine.Pin = _DummyPin
            sys.modules["machine"] = m_machine

            m_uasyncio = types.ModuleType("uasyncio")
            m_uasyncio.ThreadSafeFlag = _DummyFlag
            sys.modules["uasyncio"] = m_uasyncio

            m_urns = types.ModuleType("urns")
            m_ifaces = types.ModuleType("urns.interfaces")
            m_lora = types.ModuleType("urns.interfaces.lora")
            m_lora.LoRaInterface = _FakeLoRaBase
            m_log = types.ModuleType("urns.log")
            m_log.log = lambda *a, **kw: None
            m_log.LOG_DEBUG = 1
            m_log.LOG_ERROR = 2
            m_log.LOG_NOTICE = 3
            sys.modules["urns"] = m_urns
            sys.modules["urns.interfaces"] = m_ifaces
            sys.modules["urns.interfaces.lora"] = m_lora
            sys.modules["urns.log"] = m_log
            sys.modules.pop("radio.hybrid_lora", None)

            if "firmware" not in sys.path:
                sys.path.insert(0, "firmware")
            from app.state import WatchState
            from radio.hybrid_lora import HybridLoRaInterface

            dio1 = _DummyPin(14)
            modem = _DummyModem(dio1)
            state = WatchState()
            iface = HybridLoRaInterface({"_modem": modem, "dio1_pin": 14}, state)

            # Reuses modem's DIO1 pin and chains via set_irq_callback (never calls dio1.irq)
            self.assertIs(iface._dio1_irq_pin, dio1)
            self.assertEqual(dio1.irq_calls, [])
            self.assertIsNotNone(modem._cb)

            # Ignores TX_DONE while modem._tx is True
            modem._tx = True
            modem.fire_isr()
            self.assertFalse(iface._rx_pending)
            self.assertEqual(iface._rx_flag.sets, 0)

            # Marks RX pending and wakes poll_loop when receiving
            modem._tx = False
            modem.fire_isr()
            self.assertTrue(iface._rx_pending)
            self.assertEqual(iface._rx_flag.sets, 1)

            # Issue #3: identical BLE RNode LoRa config must NOT trigger reconfigure() or flash save
            reconfigs = []
            saves = []
            iface.reconfigure = lambda p: reconfigs.append(dict(p))
            state.save_lora_params = lambda *a: saves.append(a)
            iface.apply_rnode_config({
                "freq_khz": 868800.0,
                "bw": "125",
                "sf": 8,
                "coding_rate": 5,
                "tx_power": 14,
            })
            self.assertEqual(reconfigs, [])
            self.assertEqual(saves, [])

            # Different params DO trigger reconfigure() and save_lora_params()
            iface.apply_rnode_config({
                "freq_khz": 869555.92,
                "bw": "62.5",
                "sf": 8,
                "coding_rate": 6,
                "tx_power": 22,
            })
            self.assertEqual(len(reconfigs), 1)
            self.assertEqual(len(saves), 1)
        finally:
            for mod_name, orig in saved.items():
                if orig is None:
                    sys.modules.pop(mod_name, None)
                else:
                    sys.modules[mod_name] = orig

    def test_manual_announce_toast_reflects_result_and_errors(self):
        if "firmware" not in sys.path:
            sys.path.insert(0, "firmware")
        from app.state import WatchState

        # Bind WatchApp._manual_announce directly onto a minimal harness object
        with open("firmware/main.py", "r") as f:
            src = f.read()
        start = src.index("    def _manual_announce(")
        end = src.index("    def _on_lxmf_message(")
        fn_src = "\n".join(line[4:] for line in src[start:end].splitlines())
        ns = {"time": time}
        exec(fn_src, ns)
        manual_announce = ns["_manual_announce"]

        class _Harness:
            def __init__(self, fn):
                self.state = WatchState()
                self.lxmf = types.SimpleNamespace(announce=fn)

        # Success -> "Sent on LoRa"
        h_ok = _Harness(lambda: True)
        manual_announce(h_ok, 1000, toast_ms=2200)
        self.assertEqual(h_ok.state.toast[:2], ("ANNOUNCE", "Sent on LoRa"))
        self.assertEqual(h_ok.state.toast[2], 3200)
        self.assertTrue(h_ok.state.dirty)

        # False return -> "TX Failed"
        h_false = _Harness(lambda: False)
        manual_announce(h_false, 2000, toast_ms=2500)
        self.assertEqual(h_false.state.toast[:2], ("ANNOUNCE", "TX Failed"))
        self.assertEqual(h_false.state.toast[2], 4500)

        # Exception -> caught, logged, toast shows "TX Failed"
        def _boom():
            raise RuntimeError("spi busy")

        h_err = _Harness(_boom)
        manual_announce(h_err, 3000)
        self.assertEqual(h_err.state.toast[:2], ("ANNOUNCE", "TX Failed"))


if __name__ == "__main__":
    unittest.main()
