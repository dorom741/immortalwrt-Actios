#!/usr/bin/env python3
"""Wrap an OpenWrt initramfs kernel in the Android v0 layout U-Boot accepts.

The input must be the JZ07U initramfs kernel artifact produced by OpenWrt's
``kernel-bin | gzip | append-dtb`` pipeline. Its appended FDT is moved into the
Android second-stage area so U-Boot can find it without vendor-specific scans.
This tool only creates a host-side image; it does not flash any partition.
"""

from __future__ import annotations

import argparse
import hashlib
import struct
import sys
import zlib
from pathlib import Path

ANDROID_MAGIC = b"ANDROID!"
FDT_MAGIC = b"\xd0\x0d\xfe\xed"
ARM64_IMAGE_MAGIC = b"ARM\x64"
PAGE_SIZE = 2048
HEADER_SIZE = PAGE_SIZE
MAX_FASTBOOT_DOWNLOAD = 32 * 1024 * 1024
CMDLINE = (
    "earlycon console=tty0 console=ttyMSM0,115200 "
    "rdinit=/init jz07uv10_rescue=1"
)


def align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def split_gzip_and_dtb(payload: bytes) -> tuple[bytes, bytes, bytes]:
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        image = decoder.decompress(payload)
        image += decoder.flush()
    except zlib.error as error:
        raise ValueError(f"initramfs kernel is not a valid gzip stream: {error}") from error

    dtb = decoder.unused_data
    if not decoder.eof or decoder.unconsumed_tail:
        raise ValueError("gzip stream is truncated or has unconsumed input")
    if len(image) < 0x3C or image[0x38:0x3C] != ARM64_IMAGE_MAGIC:
        raise ValueError("decompressed kernel does not contain an ARM64 Image header")
    if len(dtb) < 8 or dtb[:4] != FDT_MAGIC:
        raise ValueError("no appended FDT follows the gzip kernel stream")
    dtb_size = struct.unpack_from(">I", dtb, 4)[0]
    if dtb_size != len(dtb):
        raise ValueError(f"appended FDT size field is {dtb_size}, actual size is {len(dtb)}")
    if b"thwc,jz07uv10" not in dtb or b"qcom,msm8916" not in dtb:
        raise ValueError("appended FDT is not the JZ07U_V10 / MSM8916 device tree")

    return payload[: len(payload) - len(dtb)], dtb, image


def validate_kernel_config(path: Path) -> None:
    config = path.read_text(encoding="utf-8", errors="replace")
    required = (
        "CONFIG_USB_CONFIGFS=y",
        "CONFIG_USB_CONFIGFS_RNDIS=y",
        "CONFIG_USB_F_RNDIS=y",
        "CONFIG_USB_CHIPIDEA_UDC=y",
        "CONFIG_PM8916_WATCHDOG=y",
        "CONFIG_WATCHDOG=y",
    )
    missing = [symbol for symbol in required if symbol not in config.splitlines()]
    if missing:
        raise ValueError(
            "final kernel config is missing rescue requirements: " + ", ".join(missing)
        )


def make_rescue_boot(template: bytes, kernel_artifact: bytes) -> tuple[bytes, dict[str, int | str]]:
    if len(template) < HEADER_SIZE or template[:8] != ANDROID_MAGIC:
        raise ValueError("template is not an Android boot image with a 2048-byte header")
    kernel_addr = struct.unpack_from("<I", template, 12)[0]
    page_size = struct.unpack_from("<I", template, 36)[0]
    header_version = struct.unpack_from("<I", template, 40)[0]
    ramdisk_size = struct.unpack_from("<I", template, 16)[0]
    if page_size != PAGE_SIZE or header_version != 0:
        raise ValueError("template must use Android boot header v0 and 2048-byte pages")
    if kernel_addr != 0x80008000:
        raise ValueError(f"template kernel address is {kernel_addr:#x}, expected 0x80008000")
    if ramdisk_size != 0:
        raise ValueError("template unexpectedly contains a separate ramdisk")

    kernel, dtb, _decompressed = split_gzip_and_dtb(kernel_artifact)
    if len(kernel) > 0xFFFFFFFF or len(dtb) > 0xFFFFFFFF:
        raise ValueError("kernel or FDT is too large for Android boot header v0")

    header = bytearray(template[:PAGE_SIZE])
    struct.pack_into("<I", header, 8, len(kernel))
    struct.pack_into("<I", header, 16, 0)
    struct.pack_into("<I", header, 24, len(dtb))
    # Header v0 has a 512-byte command line and a 1024-byte extra-command-line
    # field. Clear both so no p23 root= argument survives from the template.
    header[64:576] = bytes(512)
    header[608:1632] = bytes(1024)
    cmdline = CMDLINE.encode("ascii")
    if len(cmdline) >= 512:
        raise ValueError("rescue command line does not fit Android header v0")
    header[64 : 64 + len(cmdline)] = cmdline

    second_offset = PAGE_SIZE + align(len(kernel), PAGE_SIZE)
    output = bytearray(second_offset + align(len(dtb), PAGE_SIZE))
    output[:PAGE_SIZE] = header
    output[PAGE_SIZE : PAGE_SIZE + len(kernel)] = kernel
    output[second_offset : second_offset + len(dtb)] = dtb
    if len(output) > MAX_FASTBOOT_DOWNLOAD:
        raise ValueError(
            f"rescue boot image is {len(output)} bytes, above the 32 MiB U-Boot download limit"
        )

    info: dict[str, int | str] = {
        "kernel_size": len(kernel),
        "dtb_size": len(dtb),
        "second_offset": second_offset,
        "image_size": len(output),
        "cmdline": CMDLINE,
        "sha256": hashlib.sha256(output).hexdigest(),
    }
    return bytes(output), info


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", type=Path, required=True, help="normal JZ07U Android boot image")
    parser.add_argument("--kernel", type=Path, required=True, help="OpenWrt *-initramfs-kernel.bin artifact")
    parser.add_argument("--kernel-config", type=Path, required=True, help="final Linux .config")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    try:
        validate_kernel_config(args.kernel_config)
        image, info = make_rescue_boot(args.template.read_bytes(), args.kernel.read_bytes())
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(image)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    for key, value in info.items():
        print(f"{key}={value}")
    print(f"output={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
