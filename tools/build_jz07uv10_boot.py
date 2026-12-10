#!/usr/bin/env python3
"""Build the combined lk2nd + OpenWrt boot image for JZ07U_V10."""

import argparse
import os
import sys
import tempfile
from pathlib import Path

BOOT_MAGIC = b"ANDROID!"
BOOT_PARTITION_SIZE = 16 * 1024 * 1024
LK2ND_OFFSET = 512 * 1024
QHYPTUB_SIZE = 4 * 1024
QHYPTUB_OFFSET = LK2ND_OFFSET - QHYPTUB_SIZE
QHYPTUB_MAGIC = (0x6275747370796871).to_bytes(8, "little")
LK2ND_PAYLOAD_LIMIT = LK2ND_OFFSET - QHYPTUB_SIZE


def read_boot_image(path: Path, label: str) -> bytes:
    data = path.read_bytes()
    if len(data) < 2048 or not data.startswith(BOOT_MAGIC):
        raise ValueError(f"{label} is not an Android boot image: {path}")
    return data


def read_qhypstub(path: Path) -> bytes:
    data = path.read_bytes()
    if len(data) != QHYPTUB_SIZE:
        raise ValueError(
            f"qhypstub is {len(data)} bytes, expected exactly {QHYPTUB_SIZE} bytes"
        )
    if not any(
        data[offset:offset + 8] == QHYPTUB_MAGIC
        for offset in range(0, QHYPTUB_SIZE, 8)
    ):
        raise ValueError(f"qhypstub has no aligned magic value: {path}")
    return data


def build_combined_boot(
    lk2nd_path: Path,
    qhypstub_path: Path,
    os_boot_path: Path,
    output: Path,
) -> None:
    lk2nd = read_boot_image(lk2nd_path, "lk2nd")
    qhypstub = read_qhypstub(qhypstub_path)
    os_boot = read_boot_image(os_boot_path, "OpenWrt boot image")

    if len(lk2nd) > LK2ND_PAYLOAD_LIMIT:
        raise ValueError(
            f"lk2nd is {len(lk2nd)} bytes, larger than the 508 KiB payload limit "
            f"({LK2ND_PAYLOAD_LIMIT} bytes; 512 KiB minus the 4 KiB qhypstub slot)"
        )
    if len(os_boot) > BOOT_PARTITION_SIZE - LK2ND_OFFSET:
        raise ValueError(
            f"OpenWrt boot image is {len(os_boot)} bytes, larger than the "
            f"{BOOT_PARTITION_SIZE - LK2ND_OFFSET}-byte boot+512KiB region"
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.", dir=output.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(lk2nd)
            stream.write(bytes(QHYPTUB_OFFSET - len(lk2nd)))
            stream.write(qhypstub)
            stream.write(bytes(LK2ND_OFFSET - QHYPTUB_OFFSET - len(qhypstub)))
            stream.write(os_boot)
        os.replace(temporary, output)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lk2nd", type=Path, required=True)
    parser.add_argument("--qhypstub", type=Path, required=True)
    parser.add_argument("--os-boot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    try:
        build_combined_boot(args.lk2nd, args.qhypstub, args.os_boot, args.output)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    print(f"OK: wrote {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
