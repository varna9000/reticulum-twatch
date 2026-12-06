#!/usr/bin/env python3
"""Build single-file flashable ESP32-S3 firmware images for T-Watch Ultra & T-Watch-S3.

Produces 4 MiB merged images flashable at 0x0 with esptool:
  - tools/firmware/twatch_ultra_firmware.bin  (Quad PSRAM + 410x502 AMOLED + GNSS + BHI260 FW)
  - tools/firmware/twatch_s3_firmware.bin     (Octal PSRAM + 240x240 ST7789 + BMA423)

Each image combines:
  0x000000 .. 0x1FFFFF  Custom MicroPython v1.29.0 ESP32-S3 BLE-PM binary (ESP-IDF
                        FreeRTOS Tickless Idle + BLE Modem Sleep + Automatic Light Sleep)
                        with a 2 MiB `vfs` partition entry added at 0x8000.
  0x200000 .. 0x3FFFFF  Pre-populated LittleFS2 VFS containing board_id.py, watch firmware,
                        uP-reticulum (urns), native ed25519_iram.mpy, and lora-sx126x.
"""

import argparse
import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FW_DIR = os.path.join(HERE, "firmware")

PART_TABLE_OFF = 0x8000
VFS_OFFSET = 0x200000
VFS_SIZE = 0x200000  # 2 MiB -> 4.00 MiB total merged image
BLOCK_SIZE = 4096

BASE_BINS = {
    "twatch_ultra": os.path.join(FW_DIR, "TWATCH_ULTRA-v1.29.0-ble-pm.bin"),
    "twatch_s3": os.path.join(FW_DIR, "TWATCH_S3-v1.29.0-ble-pm.bin"),
}

SHARED_HW = (
    "__init__.py", "axp2101.py", "board.py", "drv2605.py", "pcf85063a.py", "speaker.py",
)
ULTRA_HW = (
    "board_twatch_ultra.py", "xl9555.py", "co5300.py", "cst9217.py", "bhi260.py", "gnss.py",
)
S3_HW = (
    "board_twatch_s3.py", "st7789.py", "ft6336u.py", "bma423.py",
)


def patch_partition_table(img: bytearray):
    """Append a 2 MiB `vfs` data partition at 0x200000 and recompute the ESP-IDF MD5 entry."""
    entries = bytearray()
    pos = PART_TABLE_OFF
    md5_seen = False
    while pos < PART_TABLE_OFF + 0xC00:
        ent = bytes(img[pos:pos + 32])
        if ent[:2] == b"\xaa\x50":
            entries.extend(ent)
            pos += 32
        elif ent[:2] == b"\xeb\xeb":
            expected = hashlib.md5(entries).digest()
            if ent[16:32] != expected:
                raise RuntimeError("Base binary partition table MD5 mismatch")
            md5_seen = True
            break
        else:
            break

    if not md5_seen:
        raise RuntimeError("No MD5 entry found in base partition table")

    # Append `vfs` partition: type=0x01 (data), subtype=0x81 (fat/vfs), off=0x200000, size=0x200000
    label = b"vfs".ljust(16, b"\x00")
    vfs_ent = b"\xaa\x50" + struct.pack("<BBII16sI", 0x01, 0x81, VFS_OFFSET, VFS_SIZE, label, 0)
    entries.extend(vfs_ent)
    md5_ent = b"\xeb\xeb" + (b"\xff" * 14) + hashlib.md5(entries).digest()
    table = bytes(entries) + md5_ent

    # Write table and pad remainder of sector with 0xFF
    end = PART_TABLE_OFF + len(table)
    img[PART_TABLE_OFF:end] = table
    img[end:PART_TABLE_OFF + 0x1000] = b"\xff" * (PART_TABLE_OFF + 0x1000 - end)


def _add_file(fs, local_path, remote_path):
    if "/" in remote_path:
        fs.makedirs(remote_path.rsplit("/", 1)[0], exist_ok=True)
    with open(local_path, "rb") as f:
        data = f.read()
    with fs.open(remote_path, "wb") as f:
        f.write(data)
    return len(data)


def _add_tree(fs, local_dir, remote_base):
    total = 0
    for root, _, files in os.walk(local_dir):
        if "__pycache__" in root:
            continue
        rel_root = os.path.relpath(root, local_dir)
        for fn in sorted(files):
            if fn.endswith(".pyc") or fn == ".DS_Store":
                continue
            lp = os.path.join(root, fn)
            rp = f"{remote_base}/{fn}" if rel_root == "." else f"{remote_base}/{rel_root}/{fn}"
            total += _add_file(fs, lp, rp)
    return total


def build_vfs(board, up_reticulum, lora_lib):
    from littlefs import LittleFS

    block_count = VFS_SIZE // BLOCK_SIZE
    fs = LittleFS(block_size=BLOCK_SIZE, block_count=block_count)
    total = 0

    # 1. board_id.py marker
    bid = f'BOARD = "{board}"\n'.encode("ascii")
    with fs.open("board_id.py", "wb") as f:
        f.write(bid)
    total += len(bid)

    # 2. Watch firmware
    for fn in SHARED_HW + (ULTRA_HW if board == "twatch_ultra" else S3_HW):
        total += _add_file(fs, os.path.join(ROOT, "firmware", "hw", fn), f"hw/{fn}")

    ui_files = ("__init__.py", "colors.py", "gfx.py", "qr.py",
                "faces.py" if board == "twatch_ultra" else "faces_240.py")
    for fn in ui_files:
        total += _add_file(fs, os.path.join(ROOT, "firmware", "ui", fn), f"ui/{fn}")

    total += _add_tree(fs, os.path.join(ROOT, "firmware", "app"), "app")
    total += _add_tree(fs, os.path.join(ROOT, "firmware", "radio"), "radio")
    total += _add_file(fs, os.path.join(ROOT, "firmware", "config.py"), "config.py")
    total += _add_file(fs, os.path.join(ROOT, "firmware", "main.py"), "main.py")

    if board == "twatch_ultra":
        bhi_fw = os.path.join(FW_DIR, "bhi260.fw")
        if not os.path.exists(bhi_fw):
            raise SystemExit(f"Missing {bhi_fw}")
        total += _add_file(fs, bhi_fw, "bhi260.fw")

    # 3. uP-reticulum + native ed25519 + lora-sx126x
    total += _add_tree(fs, os.path.join(up_reticulum, "firmware", "urns"), "urns")
    total += _add_file(
        fs,
        os.path.join(up_reticulum, "firmware", "lib", "ed25519_iram.mpy"),
        "lib/ed25519_iram.mpy",
    )
    total += _add_tree(fs, lora_lib, "lib/lora")

    buf = bytes(fs.context.buffer)
    assert len(buf) == VFS_SIZE
    return buf, total


def verify_image(out_path, board):
    from littlefs import LittleFS

    with open(out_path, "rb") as f:
        data = f.read()
    assert len(data) == VFS_OFFSET + VFS_SIZE, f"Unexpected size {len(data)}"

    # Verify partition table MD5 and vfs entry
    entries = bytearray()
    pos = PART_TABLE_OFF
    vfs_found = False
    while pos < PART_TABLE_OFF + 0xC00:
        ent = data[pos:pos + 32]
        if ent[:2] == b"\xaa\x50":
            entries.extend(ent)
            _, _, off, sz, lbl, _ = struct.unpack("<BBII16sI", ent[2:])
            if lbl.rstrip(b"\x00") == b"vfs" and off == VFS_OFFSET and sz == VFS_SIZE:
                vfs_found = True
            pos += 32
        elif ent[:2] == b"\xeb\xeb":
            assert ent[16:32] == hashlib.md5(entries).digest(), "MD5 verify failed"
            break
        else:
            break
    assert vfs_found, "vfs partition missing"

    # Mount LittleFS2 slice and verify key files exist
    fs = LittleFS(block_size=BLOCK_SIZE, block_count=VFS_SIZE // BLOCK_SIZE, mount=False)
    fs.context.buffer[:] = data[VFS_OFFSET:VFS_OFFSET + VFS_SIZE]
    fs.mount()
    with fs.open("board_id.py", "r") as f:
        assert f'BOARD = "{board}"' in f.read()
    for req in ("main.py", "config.py", "urns/__init__.py", "lib/ed25519_iram.mpy", "lib/lora/sx126x.py"):
        assert fs.stat(req).size > 0, f"Missing {req}"
    if board == "twatch_ultra":
        assert fs.stat("bhi260.fw").size == 109252
        assert fs.stat("ui/faces.py").size > 0
    else:
        assert fs.stat("hw/st7789.py").size > 0
        assert fs.stat("ui/faces_240.py").size > 0


def build_board(board, up_reticulum, lora_lib):
    base_path = BASE_BINS[board]
    if not os.path.exists(base_path):
        raise SystemExit(f"Missing base MicroPython binary: {base_path}")

    with open(base_path, "rb") as f:
        base_data = f.read()
    if len(base_data) > VFS_OFFSET:
        raise SystemExit(f"Base binary {len(base_data)} B exceeds VFS offset 0x{VFS_OFFSET:X}")

    merged = bytearray(b"\xff" * (VFS_OFFSET + VFS_SIZE))
    merged[:len(base_data)] = base_data
    patch_partition_table(merged)

    vfs_img, payload_bytes = build_vfs(board, up_reticulum, lora_lib)
    merged[VFS_OFFSET:VFS_OFFSET + VFS_SIZE] = vfs_img

    out_path = os.path.join(FW_DIR, f"{board}_firmware.bin")
    with open(out_path, "wb") as f:
        f.write(merged)

    verify_image(out_path, board)
    sha = hashlib.sha256(merged).hexdigest()
    print(f"OK {out_path} ({len(merged) // 1024} KiB, payload {payload_bytes // 1024} KiB)")
    print(f"   sha256: {sha}")
    return out_path, sha


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--up-reticulum", default=os.path.join(ROOT, "vendor", "uP-reticulum"))
    ap.add_argument("--lora-lib", default=os.path.abspath(os.path.join(ROOT, "..", "reticulum-tdeck", "lib", "lora")))
    ap.add_argument("--board", choices=("twatch_ultra", "twatch_s3", "all"), default="all")
    args = ap.parse_args()

    boards = ("twatch_ultra", "twatch_s3") if args.board == "all" else (args.board,)
    for b in boards:
        build_board(b, args.up_reticulum, args.lora_lib)


if __name__ == "__main__":
    main()
