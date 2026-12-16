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
import stat
import struct
import sys
import zlib
from pathlib import Path

ANDROID_MAGIC = b"ANDROID!"
FDT_MAGIC = b"\xd0\x0d\xfe\xed"
ARM64_IMAGE_MAGIC = b"ARM\x64"
GZIP_MAGIC = b"\x1f\x8b"
CPIO_MAGIC = b"070701"
PAGE_SIZE = 2048
HEADER_SIZE = PAGE_SIZE
MAX_FASTBOOT_DOWNLOAD = 32 * 1024 * 1024
INITRAMFS_REQUIRED_PATHS = frozenset(
    {
        "init",
        "bin/busybox",
        "sbin/procd",
        "sbin/uci",
        "sbin/ip",
        "usr/libexec/ip-tiny",
        "sbin/rpcd",
        "usr/sbin/uhttpd",
        "lib/libustream-ssl.so",
        "usr/lib/uhttpd_ubus.so",
        "usr/lib/rpcd/ucode.so",
        "usr/libexec/jz07uv10-rescue-watchdog",
        "etc/init.d/jz07uv10-rescue-services",
        "etc/init.d/jz07uv10-rescue-gadget",
        "etc/init.d/jz07uv10-rescue-watchdog",
        "etc/rc.d/S04jz07uv10-rescue-services",
        "etc/rc.d/S05jz07uv10-rescue-gadget",
        "etc/rc.d/S06jz07uv10-rescue-watchdog",
    }
)
CMDLINE = (
    "earlycon console=tty0 console=ttyMSM0,115200 "
    "rdinit=/init jz07uv10_rescue=1"
)


class RescueImageTooLargeError(ValueError):
    """Raised when the Android boot image reaches U-Boot's exclusive limit."""

    def __init__(self, info: dict[str, int | str]):
        self.info = info
        super().__init__(
            f"rescue boot image is {info['image_size']} bytes, "
            f"not strictly below the {info['download_limit']} byte U-Boot limit"
        )


def align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def split_gzip_and_dtb(payload: bytes) -> tuple[bytes, bytes, bytes]:
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        image = decoder.decompress(payload)
        image += decoder.flush()
    except zlib.error as error:
        raise ValueError(
            f"initramfs kernel is not a valid gzip stream: {error}"
        ) from error

    dtb = decoder.unused_data
    if not decoder.eof or decoder.unconsumed_tail:
        raise ValueError("gzip stream is truncated or has unconsumed input")
    if len(image) < 0x3C or image[0x38:0x3C] != ARM64_IMAGE_MAGIC:
        raise ValueError("decompressed kernel does not contain an ARM64 Image header")
    if len(dtb) < 8 or dtb[:4] != FDT_MAGIC:
        raise ValueError("no appended FDT follows the gzip kernel stream")
    dtb_size = struct.unpack_from(">I", dtb, 4)[0]
    if dtb_size != len(dtb):
        raise ValueError(
            f"appended FDT size field is {dtb_size}, actual size is {len(dtb)}"
        )
    if b"thwc,jz07uv10" not in dtb or b"qcom,msm8916" not in dtb:
        raise ValueError(
            "appended FDT is not the JZ07U_V10 / MSM8916 device tree"
        )

    return payload[: len(payload) - len(dtb)], dtb, image


def validate_kernel_config(path: Path) -> None:
    config = path.read_text(encoding="utf-8", errors="replace")
    required = (
        "CONFIG_BLK_DEV_INITRD=y",
        "CONFIG_INITRAMFS_COMPRESSION_GZIP=y",
        "CONFIG_RD_GZIP=y",
        "CONFIG_CONFIGFS_FS=y",
        "CONFIG_USB_CONFIGFS=y",
        "CONFIG_USB_CONFIGFS_RNDIS=y",
        "CONFIG_USB_F_RNDIS=y",
        "CONFIG_USB_GADGET=y",
        "CONFIG_USB_U_ETHER=y",
        "CONFIG_USB_CHIPIDEA_UDC=y",
        "CONFIG_PM8916_WATCHDOG=y",
        "CONFIG_WATCHDOG=y",
    )
    missing = [symbol for symbol in required if symbol not in config.splitlines()]
    if missing:
        raise ValueError(
            "final kernel config is missing rescue requirements: " + ", ".join(missing)
        )


def validate_initramfs_payload(
    path: Path, expected_cpio: Path | None = None
) -> str:
    """Validate the gzip payload and optionally match it to the raw cpio."""
    payload = path.read_bytes()
    if payload.startswith(CPIO_MAGIC):
        raise ValueError(
            f"initramfs payload {path} is uncompressed cpio; gzip compression is required"
        )
    if not payload.startswith(GZIP_MAGIC):
        raise ValueError(f"initramfs payload {path} has an unknown compression format")

    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        decompressed = decoder.decompress(payload)
        decompressed += decoder.flush()
    except zlib.error as error:
        raise ValueError(
            f"initramfs payload {path} is not a valid gzip stream: {error}"
        ) from error
    if not decoder.eof:
        raise ValueError(f"initramfs payload {path} is a truncated gzip stream")
    if decoder.unconsumed_tail or decoder.unused_data:
        raise ValueError(f"initramfs payload {path} has trailing data")
    if expected_cpio is not None:
        if decompressed != expected_cpio.read_bytes():
            raise ValueError(
                "compressed initramfs payload does not match the raw cpio"
            )
    return "gzip"


def align4(value: int) -> int:
    return (value + 3) & ~3


def parse_newc_cpio(path: Path) -> dict[str, tuple[int, bytes]]:
    """Parse the subset of the newc cpio format used by the Linux initramfs."""
    archive = path.read_bytes()
    entries: dict[str, tuple[int, bytes]] = {}
    offset = 0

    while True:
        if offset + 110 > len(archive):
            raise ValueError(f"initramfs cpio {path} is truncated")
        header = archive[offset : offset + 110]
        if header[:6] != CPIO_MAGIC:
            raise ValueError(f"initramfs cpio {path} is not in newc format")
        try:
            fields = [
                int(header[6 + index * 8 : 14 + index * 8], 16)
                for index in range(13)
            ]
        except ValueError as error:
            raise ValueError(f"initramfs cpio {path} has an invalid header") from error

        mode = fields[1]
        file_size = fields[6]
        name_size = fields[11]
        name_start = offset + 110
        name_end = name_start + name_size
        if name_end > len(archive):
            raise ValueError(f"initramfs cpio {path} has a truncated file name")
        encoded_name = archive[name_start:name_end]
        if not encoded_name.endswith(b"\0"):
            raise ValueError(f"initramfs cpio {path} has an invalid file name")
        name = encoded_name[:-1].decode("utf-8", errors="replace")
        if name == "TRAILER!!!":
            break
        if name.startswith("/"):
            raise ValueError(f"initramfs cpio {path} contains an absolute path")

        data_start = align4(name_end)
        data_end = data_start + file_size
        if data_end > len(archive):
            raise ValueError(f"initramfs cpio {path} has truncated file data")
        normalized = name[2:] if name.startswith("./") else name
        if normalized and normalized in entries:
            raise ValueError(
                f"initramfs cpio {path} contains duplicate path {normalized}"
            )
        if normalized:
            entries[normalized] = (mode, archive[data_start:data_end])
        offset = align4(data_end)

    return entries


def validate_initramfs_contents(path: Path) -> int:
    """Ensure the rescue runtime files are present in the generated cpio."""
    entries = parse_newc_cpio(path)
    missing = sorted(INITRAMFS_REQUIRED_PATHS - entries.keys())
    if missing:
        raise ValueError(
            "initramfs cpio is missing required rescue files: " + ", ".join(missing)
        )

    mode, target_data = entries["sbin/ip"]
    if not stat.S_ISLNK(mode):
        raise ValueError("initramfs cpio path sbin/ip is not a symlink")
    target = target_data.decode("utf-8", errors="replace").rstrip("\0")
    if Path(target).name != "ip-tiny":
        raise ValueError(
            f"initramfs cpio path sbin/ip points to {target!r}, expected ip-tiny"
        )
    return len(entries)


def report_value(value: int | str) -> str:
    return str(value).replace("\n", "\\n")


def write_report(path: Path, info: dict[str, int | str], status: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["report_version=1", f"status={status}"]
    lines.extend(f"{key}={report_value(value)}" for key, value in info.items())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def make_rescue_boot(
    template: bytes, kernel_artifact: bytes
) -> tuple[bytes, dict[str, int | str]]:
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

    kernel, dtb, decompressed = split_gzip_and_dtb(kernel_artifact)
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

    info: dict[str, int | str] = {
        "template_size": len(template),
        "android_header_size": PAGE_SIZE,
        "kernel_size": len(kernel),
        "kernel_payload_compressed_size": len(kernel),
        "kernel_payload_decompressed_size": len(decompressed),
        "kernel_artifact_size": len(kernel_artifact),
        "dtb_size": len(dtb),
        "second_offset": second_offset,
        "alignment_padding_size": (
            len(output) - PAGE_SIZE - len(kernel) - len(dtb)
        ),
        "image_size": len(output),
        "download_limit": MAX_FASTBOOT_DOWNLOAD,
        "download_limit_mib": MAX_FASTBOOT_DOWNLOAD // (1024 * 1024),
        "download_headroom": MAX_FASTBOOT_DOWNLOAD - len(output),
        "cmdline": CMDLINE,
        "sha256": hashlib.sha256(output).hexdigest(),
    }
    if len(output) >= MAX_FASTBOOT_DOWNLOAD:
        raise RescueImageTooLargeError(info)
    return bytes(output), info


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--template",
        type=Path,
        required=True,
        help="normal JZ07U Android boot image",
    )
    parser.add_argument(
        "--kernel",
        type=Path,
        required=True,
        help="OpenWrt *-initramfs-kernel.bin artifact",
    )
    parser.add_argument(
        "--kernel-config", type=Path, required=True, help="final Linux .config"
    )
    parser.add_argument(
        "--initramfs-cpio",
        type=Path,
        required=True,
        help="uncompressed initramfs cpio embedded in the kernel",
    )
    parser.add_argument(
        "--initramfs-payload",
        type=Path,
        required=True,
        help="compressed initramfs payload embedded in vmlinux",
    )
    parser.add_argument(
        "--report", type=Path, help="write a machine-readable size report"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    compression = "unknown"
    initramfs_entry_count = 0

    try:
        validate_kernel_config(args.kernel_config)
        compression = validate_initramfs_payload(
            args.initramfs_payload, args.initramfs_cpio
        )
        initramfs_entry_count = validate_initramfs_contents(args.initramfs_cpio)
        image, info = make_rescue_boot(args.template.read_bytes(), args.kernel.read_bytes())
        info["initramfs_compression"] = compression
        info["initramfs_cpio_size"] = args.initramfs_cpio.stat().st_size
        info["initramfs_payload_size"] = args.initramfs_payload.stat().st_size
        info["initramfs_entry_count"] = initramfs_entry_count
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(image)
    except RescueImageTooLargeError as error:
        error.info["initramfs_compression"] = compression
        error.info["initramfs_cpio_size"] = args.initramfs_cpio.stat().st_size
        error.info["initramfs_payload_size"] = args.initramfs_payload.stat().st_size
        error.info["initramfs_entry_count"] = initramfs_entry_count
        if args.report:
            write_report(args.report, error.info, "too_large")
        print(f"ERROR: {error}", file=sys.stderr)
        for key, value in error.info.items():
            print(f"{key}={value}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        error_info: dict[str, int | str] = {
            "error": str(error),
            "initramfs_compression": compression,
        }
        if args.initramfs_cpio.exists():
            error_info["initramfs_cpio_size"] = args.initramfs_cpio.stat().st_size
        if args.initramfs_payload.exists():
            error_info["initramfs_payload_size"] = args.initramfs_payload.stat().st_size
        if args.report:
            write_report(args.report, error_info, "error")
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    if args.report:
        write_report(args.report, info, "ok")
    for key, value in info.items():
        print(f"{key}={value}")
    print(f"output={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
