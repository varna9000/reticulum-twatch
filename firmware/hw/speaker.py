"""MAX98357A I2S speaker chime synthesizer for LilyGO T-Watch Ultra.

Pins: BCLK=9, WCLK=10, DOUT=11. Powered on-demand via AXP2101 BLDO2 (3.3V)
so idle speaker draw is 0 mA.

Includes:
- Fallout Pip-Boy CRT clicks, double-chirps, and Geiger-counter TX/RX ticks.
- Oblivion Drone resonant harmonic frequency-sweep chirps & scanner pings.
- Classic clean two-tone chimes.
"""

import math
import struct
import time
from machine import I2S, Pin

SPK_BCLK = 9
SPK_WCLK = 10
SPK_DOUT = 11
_RATE = 16000


def _synth_tone(freq_hz, dur_ms, amp=16000):
    """Generate 16-bit mono PCM sine wave with soft fade-in/out envelope."""
    n = max(16, int(_RATE * dur_ms / 1000))
    buf = bytearray(n * 2)
    w = 2.0 * math.pi * freq_hz / _RATE
    fade = max(1, min(n // 5, 120))
    for i in range(n):
        env = 1.0
        if i < fade:
            env = i / fade
        elif i > n - fade:
            env = (n - i) / fade
        val = int(math.sin(w * i) * amp * env)
        struct.pack_into("<h", buf, i * 2, val)
    return buf


def _synth_sweep(f0, f1, dur_ms, amp=15000, harm2=0.38, vibrato_hz=0.0):
    """Synthesize an Oblivion-Drone-style resonant harmonic pitch sweep."""
    n = max(24, int(_RATE * dur_ms / 1000))
    buf = bytearray(n * 2)
    phase = 0.0
    two_pi = 2.0 * math.pi
    inv_rate = 1.0 / _RATE
    fade_in = max(1, min(n // 6, 90))
    fade_out = max(1, min(n // 3, 240))
    df = (f1 - f0) / n
    for i in range(n):
        f = f0 + df * i
        if vibrato_hz:
            f += 28.0 * math.sin(two_pi * vibrato_hz * i * inv_rate)
        phase += two_pi * f * inv_rate
        # Fundamental + glassy 2nd harmonic + subtle metallic 2.76x overtone
        s = math.sin(phase) + harm2 * math.sin(phase * 2.0) + 0.14 * math.sin(phase * 2.76)
        env = 1.0
        if i < fade_in:
            env = i / fade_in
        elif i > n - fade_out:
            env = (n - i) / fade_out
        val = int((s / (1.14 + harm2)) * amp * env)
        if val > 32767:
            val = 32767
        elif val < -32768:
            val = -32768
        struct.pack_into("<h", buf, i * 2, val)
    return buf


class Speaker:
    def __init__(self, pmu=None, bclk=SPK_BCLK, wclk=SPK_WCLK, dout=SPK_DOUT, ldo_name="BLDO2"):
        self.pmu = pmu
        self._bclk = bclk
        self._wclk = wclk
        self._dout = dout
        self._ldo_name = ldo_name
        self._i2s = None

    def _open(self):
        if self._i2s is None:
            self._i2s = I2S(
                0,
                sck=Pin(self._bclk),
                ws=Pin(self._wclk),
                sd=Pin(self._dout),
                mode=I2S.TX,
                bits=16,
                format=I2S.MONO,
                rate=_RATE,
                ibuf=1024,
            )

    def _close(self):
        if self._i2s is not None:
            try:
                self._i2s.deinit()
            except Exception:
                pass
            self._i2s = None
        # Release I2S pins to high-Z so ESP32 never back-feeds unpowered MAX98357A
        for p in (self._bclk, self._wclk, self._dout):
            try:
                Pin(p, Pin.IN)
            except Exception:
                pass

    def _play_buffers(self, bufs):
        """Power speaker LDO (if any), stream PCM buffers with clean lead-in/drain, power off."""
        try:
            if self.pmu is not None and self._ldo_name:
                self.pmu.set_ldo(self._ldo_name, 3300, True)
            self._open()
            # Give MAX98357A ~40 ms with active clocks to exit shutdown cleanly
            self._i2s.write(bytes(1280))
            for b in bufs:
                self._i2s.write(b)
            # Drain DMA ring completely before cutting power
            self._i2s.write(bytes(1280))
            time.sleep_ms(45)
        except Exception as e:
            print("Speaker error:", e)
        finally:
            self._close()
            if self.pmu is not None and self._ldo_name:
                try:
                    self.pmu.set_ldo(self._ldo_name, 3300, False)
                except Exception:
                    pass

    def play_sequence(self, notes, amp=16000):
        """Play list of (freq_hz, dur_ms) tuples; freq=0 inserts silence."""
        bufs = []
        for freq, dur in notes:
            if freq <= 0:
                bufs.append(bytes(max(16, int(_RATE * dur / 1000)) * 2))
            else:
                bufs.append(_synth_tone(freq, dur, amp=amp))
        self._play_buffers(bufs)

    def play_tap(self, theme="fallout"):
        if theme == "fallout":
            self.play_sequence(((1320, 35),), amp=15000)
        elif theme == "oblivion":
            # Sleek descending Drone UI crystal chirp
            self._play_buffers((_synth_sweep(2150, 1420, 42, amp=14500, harm2=0.4),))
        else:
            self.play_sequence(((1050, 35),), amp=15000)

    def play_alert(self, theme="fallout"):
        if theme == "fallout":
            self.play_sequence(((980, 80), (0, 35), (1480, 120)), amp=22000)
        elif theme == "oblivion":
            # Oblivion Drone interrogation warble + high crystalline lock ping
            self._play_buffers((
                _synth_sweep(420, 680, 95, amp=19000, harm2=0.45, vibrato_hz=32.0),
                bytes(int(_RATE * 0.03) * 2),
                _synth_sweep(1380, 1980, 115, amp=20000, harm2=0.35),
            ))
        else:
            self.play_sequence(((880, 90), (0, 35), (1320, 130)), amp=21000)

    def play_connect(self, theme="fallout"):
        if theme == "fallout":
            self.play_sequence(((740, 65), (1180, 95)), amp=18000)
        elif theme == "oblivion":
            self._play_buffers((
                _synth_sweep(620, 1240, 85, amp=17000, harm2=0.4),
                _synth_sweep(1240, 1860, 110, amp=18000, harm2=0.3),
            ))
        else:
            self.play_sequence(((1046, 65), (1568, 95)), amp=18000)

    def play_geiger_tick(self, is_tx=False):
        """Short Fallout Pip-Boy Geiger-counter click for LoRa airwave TX/RX."""
        if is_tx:
            self.play_sequence(((4000, 14), (0, 10), (2800, 14)), amp=18000)
        else:
            self.play_sequence(((3400, 14),), amp=16000)

    def play_drone_rf(self, is_tx=False):
        """Oblivion Drone sci-fi harmonic sweep for LoRa airwave TX/RX."""
        if is_tx:
            # Ascending Drone target-lock chirp
            self._play_buffers((
                _synth_sweep(760, 1680, 58, amp=16500, harm2=0.42),
                bytes(int(_RATE * 0.015) * 2),
                _synth_sweep(1920, 2120, 38, amp=15500, harm2=0.30),
            ))
        else:
            # Resonant downward Drone scanner ping
            self._play_buffers((
                _synth_sweep(1520, 940, 56, amp=15000, harm2=0.45, vibrato_hz=26.0),
            ))
