"""Board selector for LilyGO T-Watch Ultra vs T-Watch-S3.

Mirrors the reticulum-tdeck board_id.py marker pattern:
  - board_id.py is a one-line marker written by tools/deploy_all.sh:
      BOARD = "twatch_ultra"   (or "twatch_s3")
  - If board_id.py is absent, defaults to "twatch_ultra" so existing Ultra
    installs continue working untouched.
"""

from micropython import const

# Shared touch gesture constants across all watch boards
GESTURE_NONE  = const(0)
GESTURE_TAP   = const(1)
GESTURE_LEFT  = const(2)
GESTURE_RIGHT = const(3)
GESTURE_UP    = const(4)
GESTURE_DOWN  = const(5)

try:
    from board_id import BOARD
except ImportError:
    BOARD = "twatch_ultra"

if BOARD == "twatch_ultra":
    from .board_twatch_ultra import WatchBoard, TWatchUltra
elif BOARD == "twatch_s3":
    from .board_twatch_s3 import WatchBoard, TWatchS3
else:
    raise ValueError("unknown BOARD in board_id.py: %r" % (BOARD,))
