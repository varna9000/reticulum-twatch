#!/usr/bin/env python3
"""Sync Reticulum T-Watch hardware RTC & timezone offset to host local time over USB.

Usage:
    WATCH_PORT=/dev/cu.usbmodem101 python3 tools/sync_time.py
"""

import os
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from deploy import RawREPL, PORT  # noqa: E402


def sync_watch_time(port=None, reset=True):
    port = port or os.environ.get("WATCH_PORT", PORT)
    repl = RawREPL(port=port)
    try:
        # Capture host clock right after REPL connects for sub-second accuracy
        now = datetime.now().astimezone()
        tz_min = int(now.utcoffset().total_seconds() // 60)
        yr, mo, dy, hr, mn, sc = now.year, now.month, now.day, now.hour, now.minute, now.second
        wd = now.weekday()  # 0=Mon..6=Sun

        out = repl.exec(
            "from hw.board import WatchBoard\n"
            "from app.state import WatchState\n"
            "b = WatchBoard()\n"
            "b.init(init_display=False, init_touch=False)\n"
            f"b.set_datetime({yr}, {mo}, {dy}, {wd}, {hr}, {mn}, {sc})\n"
            "st = WatchState()\n"
            "st.load_prefs()\n"
            f"st.set_tz_offset_min({tz_min})\n"
            "print('RTC NOW:', b.rtc.datetime(), 'TZ_MIN:', st.tz_offset_min)\n",
            timeout=15.0,
        )
        print(out.strip())
        if reset:
            repl.ser.write(b"\x02\r\nimport machine; machine.reset()\r\n")
            repl.ser.flush()
            time.sleep(0.1)
            repl.ser.close()
        else:
            repl.close()
    except Exception:
        repl.ser.close()
        raise


if __name__ == "__main__":
    sync_watch_time(sys.argv[1] if len(sys.argv) > 1 else None)
