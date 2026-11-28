#!/usr/bin/env python3
"""Reliable MicroPython uploader/runner for ESP32-S3 USB-Serial/JTAG on macOS.

Standard `mpremote cp` can overrun the 64-byte ESP32-S3 USB-Serial/JTAG RX FIFO
on macOS, corrupting uploaded files. This tool writes in small paced chunks
over raw REPL and verifies byte counts.
"""

import base64
import os
import sys
import time
import zlib
import serial

PORT = os.environ.get("WATCH_PORT", "/dev/cu.usbmodem1101")


class RawREPL:
    def __init__(self, port=PORT, baud=115200):
        self.ser = serial.Serial(port, baud, timeout=0.2)
        self._rx = bytearray()
        self._enter_raw()

    def _write_paced(self, data: bytes, chunk=32, delay=0.012):
        for i in range(0, len(data), chunk):
            self.ser.write(data[i:i + chunk])
            self.ser.flush()
            time.sleep(delay)

    def _read_until(self, marker: bytes, timeout=5.0) -> bytes:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            idx = self._rx.find(marker)
            if idx != -1:
                end = idx + len(marker)
                res = bytes(self._rx[:end])
                del self._rx[:end]
                return res
            n = self.ser.in_waiting
            if n:
                self._rx.extend(self.ser.read(n))
            else:
                time.sleep(0.005)
        raise TimeoutError(f"Timeout waiting for {marker!r}; got {bytes(self._rx[-120:])!r}")

    def _enter_raw(self):
        # Exit any stuck raw REPL and interrupt running code (WITHOUT Ctrl-D soft reset!)
        for _ in range(3):
            self.ser.write(b"\x02\r\x03\x03")
            time.sleep(0.35)
            self.ser.reset_input_buffer()
            self._rx.clear()
            self.ser.write(b"\x01")
            try:
                self._read_until(b"raw REPL; CTRL-B to exit\r\n>", timeout=2.5)
                return
            except TimeoutError:
                pass
        raise TimeoutError("Could not enter raw REPL after 3 attempts")

    def exec(self, code: str, timeout=15.0) -> str:
        data = code.encode("utf-8")
        for _try in range(3):
            time.sleep(0.01)
            # Use MicroPython flow-controlled raw-paste mode (Ctrl-E, 'A', 0x01)
            self.ser.write(b"\x05A\x01")
            self.ser.flush()
            resp = self._read_exact(2, timeout=2.0)
            if resp == b"R\x01":
                break
            self._enter_raw()
        else:
            raise RuntimeError(f"Raw-paste rejected: {resp!r}")
        win_bytes = self._read_exact(2, timeout=2.0)
        window = win_bytes[0] | (win_bytes[1] << 8)
        rem = window
        i = 0
        while i < len(data):
            while rem == 0:
                b = self._read_exact(1, timeout=3.0)
                if b == b"\x01":
                    rem += window
                elif b == b"\x04":
                    break
            n = min(rem, len(data) - i, 16)
            self.ser.write(data[i:i + n])
            self.ser.flush()
            time.sleep(0.003)
            i += n
            rem -= n
        self.ser.write(b"\x04")
        self.ser.flush()
        while True:
            b = self._read_exact(1, timeout=3.0)
            if b == b"\x04":
                break
        stdout = self._read_until(b"\x04", timeout=timeout)[:-1].decode("utf-8", errors="replace")
        stderr = self._read_until(b"\x04>", timeout=timeout)[:-2].decode("utf-8", errors="replace")
        if stderr.strip():
            raise RuntimeError(stderr.strip())
        return stdout

    def _read_exact(self, n: int, timeout=3.0) -> bytes:
        t0 = time.monotonic()
        while len(self._rx) < n and (time.monotonic() - t0 < timeout):
            avail = self.ser.in_waiting
            if avail:
                self._rx.extend(self.ser.read(avail))
            else:
                time.sleep(0.002)
        if len(self._rx) < n:
            raise TimeoutError(f"Expected {n} bytes, got {len(self._rx)}: {bytes(self._rx)!r}")
        res = bytes(self._rx[:n])
        del self._rx[:n]
        return res

    def mkdir_p(self, remote_dir: str):
        parts = [p for p in remote_dir.strip("/").split("/") if p]
        cur = ""
        for p in parts:
            cur = f"{cur}/{p}" if cur else p
            self.exec(f"import os\ntry:\n os.mkdir({cur!r})\nexcept OSError:\n pass\n")

    def put(self, local_path: str, remote_path: str, force: bool = False):
        remote_dir = os.path.dirname(remote_path)
        if remote_dir:
            self.mkdir_p(remote_dir)
        with open(local_path, "rb") as f:
            data = f.read()
        if not force:
            crc_all = zlib.crc32(data) & 0xFFFFFFFF
            chk = self.exec(
                f"import os, binascii\n"
                f"try:\n"
                f" if os.stat({remote_path!r})[6]=={len(data)}:\n"
                f"  with open({remote_path!r},'rb') as _f: print(binascii.crc32(_f.read()))\n"
                f" else: print(-1)\n"
                f"except OSError:\n print(-1)\n"
            ).strip()
            if chk == str(crc_all):
                print(f"  skip {remote_path} (unchanged, {len(data)} B)")
                return
        self.exec(f"import binascii\n_f=open({remote_path!r},'wb')\n")
        # 90 raw bytes -> 120 base64 chars per chunk, CRC32-verified with auto-retry
        for i in range(0, len(data), 90):
            raw = data[i:i + 90]
            b64 = base64.b64encode(raw).decode("ascii")
            crc = zlib.crc32(raw) & 0xFFFFFFFF
            for attempt in range(5):
                try:
                    self.exec(
                        f"_b=binascii.a2b_base64('{b64}')\n"
                        f"assert binascii.crc32(_b)=={crc}\n"
                        f"_f.write(_b)\n"
                    )
                    break
                except Exception:
                    if attempt == 4:
                        raise
                    self._enter_raw()
        sz = self.exec(f"_f.close()\nimport os\nprint(os.stat({remote_path!r})[6])\n").strip()
        if int(sz) != len(data):
            raise IOError(f"Size mismatch on {remote_path}: got {sz}, expected {len(data)}")
        print(f"  put {local_path} -> :{remote_path} ({len(data)} B)")

    def put_tree(self, local_dir: str, remote_base: str = ""):
        for root, _, files in os.walk(local_dir):
            if "__pycache__" in root:
                continue
            rel_root = os.path.relpath(root, local_dir)
            for fn in sorted(files):
                if fn.endswith(".pyc") or fn == ".DS_Store":
                    continue
                lp = os.path.join(root, fn)
                if rel_root == ".":
                    rp = f"{remote_base}/{fn}" if remote_base else fn
                else:
                    rp = f"{remote_base}/{rel_root}/{fn}" if remote_base else f"{rel_root}/{fn}"
                self.put(lp, rp)

    def close(self):
        self.ser.write(b"\x02")  # exit raw REPL
        self.ser.close()


def main():
    args = sys.argv[1:]
    if not args:
        print("Usage: deploy.py put <local> <remote> | sync <dir> [remote] | run <script.py>")
        sys.exit(1)
    repl = RawREPL()
    try:
        cmd = args[0]
        if cmd == "put":
            repl.put(args[1], args[2])
        elif cmd == "sync":
            repl.put_tree(args[1], args[2] if len(args) > 2 else "")
        elif cmd == "run":
            with open(args[1], "r") as f:
                code = f.read()
            print(repl.exec(code, timeout=30.0), end="")
        elif cmd == "exec":
            print(repl.exec(args[1], timeout=30.0), end="")
        else:
            raise ValueError(f"Unknown command: {cmd}")
    finally:
        repl.close()


if __name__ == "__main__":
    main()
