#!/usr/bin/env python3
"""Rebuild a JZ07U_V10 boot image with a new kernel and a new device tree.

The kernel on this board hangs before it produces any output, so the only
way to find out how far the boot got is to have the kernel leave a marker
in DRAM.  That marker is written by a diagnostic patch to the kernel, so
the kernel has to be rebuilt and put back into the boot image together
with a device tree that reserves the marker page.

This takes an existing repacked boot image (one that already has the
device tree in the Android "second stage" area, which is what U-Boot
reads) and replaces both the kernel area and the device tree, keeping the
layout the bootloader expects.

The device tree must have the same layout as the one it replaces: the
"second stage" area of an Android boot image has a fixed size, so a device
tree of a different size changes the size of the image.  That is fine here
as long as the image stays inside the download limit of the bootloader
(32 MiB) and inside the boot partition (16 MiB), both of which are checked.

The kernel is stored gzip compressed, like the image it replaces, because
that is the format the bootloader of this board expects.
"""

import gzip
import struct
import sys
from pathlib import Path

BOOT_MAGIC = b"ANDROID!"
# The largest image the bootloader can download into its fastboot buffer.
MAX_IMAGE_SIZE = 32 * 1024 * 1024
# The size of the boot partition.
BOOT_PARTITION_SIZE = 16 * 1024 * 1024
# The magic of a flattened device tree.
DTB_MAGIC = b"\xd0\x0d\xfe\xed"
# The magic of an ARM64 Linux kernel image, at offset 0x38.
ARM64_IMAGE_MAGIC = b"ARM\x64"


def align(n: int, page: int) -> int:
    return (n + page - 1) // page * page


def read_android_header(data: bytes, label: str):
    if len(data) < 2048 or not data.startswith(BOOT_MAGIC):
        raise SystemExit(f"{label} is not an Android boot image")
    page = struct.unpack_from("<I", data, 36)[0]
    kernel_size = struct.unpack_from("<I", data, 8)[0]
    second_size = struct.unpack_from("<I", data, 24)[0]
    return page, kernel_size, second_size


def read_second_area(data: bytes, page: int, kernel_size: int, second_size: int):
    """Read the device tree out of the "second stage" area.

    The second stage area starts at the page boundary after the kernel and
    holds the device tree.
    """
    second_off = page + align(kernel_size, page)
    dtb = data[second_off : second_off + second_size]
    if len(dtb) != second_size:
        raise SystemExit("the second stage area is shorter than its header says")
    if dtb[:4] != DTB_MAGIC:
        raise SystemExit("the second stage area does not hold a device tree")
    size_field = struct.unpack_from(">I", dtb, 4)[0]
    if size_field != len(dtb):
        raise SystemExit(
            f"device tree size mismatch: header says {size_field}, "
            f"found {len(dtb)}"
        )
    return dtb


def check_dtb(dtb: bytes, label: str) -> None:
    if not dtb.startswith(DTB_MAGIC):
        raise SystemExit(f"{label} is not a flattened device tree")
    size_field = struct.unpack_from(">I", dtb, 4)[0]
    if size_field != len(dtb):
        raise SystemExit(f"{label} has an inconsistent size field")


def check_kernel(image: bytes, label: str) -> None:
    if len(image) < 0x40:
        raise SystemExit(f"{label} is too short to be a kernel image")
    if image[0x38:0x3C] != ARM64_IMAGE_MAGIC:
        raise SystemExit(f"{label} does not carry the ARM64 image magic")


def main() -> int:
    if len(sys.argv) != 5:
        print(
            "usage: repack_boot_with_kernel_and_dtb.py <in.img> <Image> <new.dtb> <out.img>",
            file=sys.stderr,
        )
        return 2

    src = Path(sys.argv[1]).read_bytes()
    kernel_image = Path(sys.argv[2]).read_bytes()
    new_dtb = Path(sys.argv[3]).read_bytes()
    out_path = Path(sys.argv[4])

    page, kernel_size, second_size = read_android_header(src, "source")
    if second_size == 0:
        raise SystemExit(
            "the source image has no second stage area, so it has no device "
            "tree to replace; use the repacked image instead"
        )

    check_kernel(kernel_image, "the new kernel")
    check_dtb(new_dtb, "the new device tree")

    # The kernel area of the source holds a gzip stream; the new kernel has
    # to be stored the same way, because that is what the bootloader of this
    # board expects to find.
    kernel = gzip.compress(kernel_image, 9, mtime=0)

    old_dtb = read_second_area(src, page, kernel_size, second_size)

    print(f"source         : {sys.argv[1]}")
    print(f"page           : {page}")
    print(f"old kernel     : {kernel_size} bytes (gzip)")
    print(f"new kernel     : {len(kernel_image)} bytes raw, {len(kernel)} bytes gzip")
    print(f"old device tree: {len(old_dtb)}")
    print(f"new device tree: {len(new_dtb)}")

    # The command line has to survive: it is what tells the kernel which
    # partition to mount as the root filesystem.
    hdr = bytearray(src[:page])
    struct.pack_into("<I", hdr, 8, len(kernel))
    struct.pack_into("<I", hdr, 24, len(new_dtb))

    second_off = page + align(len(kernel), page)
    out = bytearray(second_off + align(len(new_dtb), page))
    out[:page] = hdr
    out[page : page + len(kernel)] = kernel
    out[second_off : second_off + len(new_dtb)] = new_dtb

    if len(out) >= MAX_IMAGE_SIZE:
        raise SystemExit(
            f"the image is {len(out)} bytes, which does not fit in the "
            f"bootloader's {MAX_IMAGE_SIZE} byte download buffer"
        )
    if len(out) > BOOT_PARTITION_SIZE:
        raise SystemExit(
            f"the image is {len(out)} bytes, which does not fit in the "
            f"{BOOT_PARTITION_SIZE} byte boot partition"
        )

    out_path.write_bytes(out)
    print(f"written        : {out_path} ({len(out)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
