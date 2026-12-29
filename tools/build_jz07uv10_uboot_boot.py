#!/usr/bin/env python3
"""Build a U-Boot-bootable boot image for JZ07U_V10.

U-Boot's ARM boot path hands the kernel its device tree through a register,
and when the Android boot image carries none it panics with "FDT and ATAGS
support not compiled in" (arch/arm/lib/bootm.c, boot_prep_linux) and resets.

The OpenWrt msm89xx pipeline builds its boot image as
``kernel-bin | gzip | append-dtb | aboot-img``: the device tree is appended
to the kernel payload where U-Boot never looks, and the second-stage area is
empty.  The combined lk2nd + qhypstub + OS image goes further and hides the
whole OS payload behind a 512 KiB lk2nd prefix.  Neither is bootable by this
board's U-Boot: the December 2026 CI image reset the board with exactly that
panic.

This tool rewrites the OS payload into the layout the rescue image already
proved on hardware -- Android v0 header, the gzip kernel stream in the kernel
area, the device tree in the second-stage area -- keeping the template's
header fields (kernel address, page size, command line) untouched.

  --os-boot FILE       an OpenWrt msm89xx boot image (what
                       *-ext4-boot.img.gz unpacks to; the CI uses this)
  --from-combined FILE the combined lk2nd + qhypstub + OS image shipped in
                       the CI flash package; the OS payload is taken from
                       offset 512 KiB
  --output FILE        the U-Boot bootable image
  --cmdline STR        replace the kernel command line (by default the
                       template's command line is kept; it must carry
                       root=/dev/mmcblk0p23 either way)
"""

import argparse
import struct
import sys
import zlib
from pathlib import Path

BOOT_MAGIC = b"ANDROID!"
FDT_MAGIC = b"\xd0\x0d\xfe\xed"
ARM64_IMAGE_MAGIC = b"ARM\x64"
PAGE_SIZE = 2048
HEADER_SIZE = PAGE_SIZE
LK2ND_OFFSET = 512 * 1024
BOOT_PARTITION_SIZE = 16 * 1024 * 1024
# The autoboot U-Boot reads a fixed 10292-sector window from the boot
# partition (mmc read ... 0x2834).  A larger image is only fully reachable
# through `fastboot boot`, or through a bootcmd that reads the whole
# partition.
BOOTCMD_SECTORS = 10292
REQUIRED_ROOT = "/dev/mmcblk0p23"

CMDLINE_OFFSET, CMDLINE_SIZE = 64, 512


def fail(message: str) -> "NoReturn":  # type: ignore[valid-type]
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def align(value: int, alignment: int = PAGE_SIZE) -> int:
    return (value + alignment - 1) // alignment * alignment


def read_android_boot(path: Path, label: str) -> bytes:
    data = path.read_bytes()
    if len(data) < HEADER_SIZE or not data.startswith(BOOT_MAGIC):
        fail(f"{label} is not an Android boot image: {path}")
    return data


def parse_header(data: bytes, label: str) -> dict:
    page_size = struct.unpack_from("<I", data, 36)[0]
    header_version = struct.unpack_from("<I", data, 40)[0]
    if page_size != PAGE_SIZE:
        fail(f"{label} uses a {page_size}-byte page size, expected {PAGE_SIZE}")
    if header_version != 0:
        fail(f"{label} declares header version {header_version}, expected 0")
    if struct.unpack_from("<I", data, 16)[0] != 0:
        fail(f"{label} carries a ramdisk; this tool only handles ramdisk-less images")
    return {
        "kernel_size": struct.unpack_from("<I", data, 8)[0],
        "kernel_addr": struct.unpack_from("<I", data, 12)[0],
        "second_size": struct.unpack_from("<I", data, 24)[0],
        "second_addr": struct.unpack_from("<I", data, 28)[0],
        "cmdline": data[CMDLINE_OFFSET : CMDLINE_OFFSET + CMDLINE_SIZE]
        .split(b"\0")[0]
        .decode("utf-8", "replace"),
    }


def split_gzip_and_dtb(payload: bytes, label: str) -> tuple[bytes, bytes, bytes]:
    """Split the msm89xx kernel payload into the gzip stream and its appended FDT.

    Mirrors build_jz07uv10_rescue_boot.py, whose output this layout matches.
    """
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        image = decoder.decompress(payload)
        image += decoder.flush()
    except zlib.error as error:
        fail(f"{label} kernel payload is not a valid gzip stream: {error}")
    if not decoder.eof or decoder.unconsumed_tail:
        fail(f"{label} kernel payload has a truncated gzip stream")

    dtb = decoder.unused_data
    if len(image) < 0x3C or image[0x38:0x3C] != ARM64_IMAGE_MAGIC:
        fail(f"{label} kernel payload does not hold an ARM64 Image")
    if len(dtb) < 8 or dtb[:4] != FDT_MAGIC:
        fail(f"{label} kernel payload has no appended FDT for the second stage")
    declared = struct.unpack_from(">I", dtb, 4)[0]
    if declared != len(dtb):
        fail(f"{label} appended FDT declares {declared} bytes but is {len(dtb)}")
    if b"thwc,jz07uv10" not in dtb or b"qcom,msm8916" not in dtb:
        fail(f"{label} appended FDT is not the JZ07U_V10 / MSM8916 device tree")

    return payload[: len(payload) - len(dtb)], dtb, image


def extract_os_boot(data: bytes, label: str) -> bytes:
    """Take the OpenWrt OS boot image out of the combined lk2nd image."""
    if len(data) <= LK2ND_OFFSET + HEADER_SIZE:
        fail(
            f"{label} is {len(data)} bytes; the combined image carries its OS "
            f"payload behind the 512 KiB lk2nd prefix, so it must be larger"
        )
    return data[LK2ND_OFFSET:]


def build_output(
    template: bytes, header: dict, kernel: bytes, dtb: bytes, cmdline: str
) -> bytes:
    out_header = bytearray(template[:HEADER_SIZE])
    struct.pack_into("<I", out_header, 8, len(kernel))
    struct.pack_into("<I", out_header, 24, len(dtb))
    encoded = cmdline.encode()
    if len(encoded) >= CMDLINE_SIZE:
        fail(f"command line is {len(encoded)} bytes, the header holds {CMDLINE_SIZE - 1}")
    out_header[CMDLINE_OFFSET : CMDLINE_OFFSET + CMDLINE_SIZE] = encoded.ljust(
        CMDLINE_SIZE, b"\0"
    )

    second_offset = HEADER_SIZE + align(len(kernel))
    output = bytearray(second_offset + align(len(dtb)))
    output[:HEADER_SIZE] = out_header
    output[HEADER_SIZE : HEADER_SIZE + len(kernel)] = kernel
    output[second_offset : second_offset + len(dtb)] = dtb
    return bytes(output)


def check_cmdline(cmdline: str) -> str:
    if REQUIRED_ROOT not in cmdline:
        fail(
            f"command line {cmdline!r} does not mount {REQUIRED_ROOT}; refusing "
            "to build a boot image for the wrong device"
        )
    return cmdline


def convert(os_boot: bytes, label: str, cmdline_override: str | None) -> bytes:
    header = parse_header(os_boot, label)
    if header["second_size"] != 0:
        fail(f"{label} already has a {header['second_size']}-byte second stage")
    if header["kernel_addr"] != 0x80008000:
        fail(
            f"{label} kernel address is {header['kernel_addr']:#x}, expected 0x80008000"
        )

    kernel_start = struct.unpack_from("<I", os_boot, 36)[0]
    kernel_size = header["kernel_size"]
    if kernel_start + kernel_size > len(os_boot):
        fail(f"{label} declares a {kernel_size}-byte kernel beyond the file end")
    payload = os_boot[kernel_start : kernel_start + kernel_size]

    kernel, dtb, _image = split_gzip_and_dtb(payload, label)
    cmdline = check_cmdline(cmdline_override or header["cmdline"])
    return build_output(os_boot, header, kernel, dtb, cmdline)


def report(output: Path) -> None:
    size = output.stat().st_size
    if size > BOOT_PARTITION_SIZE:
        fail(
            f"boot image is {size} bytes, larger than the "
            f"{BOOT_PARTITION_SIZE // (1024 * 1024)} MiB boot partition"
        )
    if size > BOOTCMD_SECTORS * 512:
        print(
            f"OK: wrote {output} ({size} bytes). WARNING: this does not fit the "
            f"{BOOTCMD_SECTORS}-sector bootcmd read of the current autoboot "
            "U-Boot; flash it, but until the bootcmd reads the whole partition "
            "only `fastboot boot` can launch it."
        )
    else:
        print(
            f"OK: wrote {output} ({size} bytes). It fits the "
            f"{BOOTCMD_SECTORS}-sector bootcmd read of the autoboot U-Boot."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--os-boot", type=Path, help="OpenWrt msm89xx boot image")
    source.add_argument(
        "--from-combined", type=Path, help="combined lk2nd + qhypstub + OS image"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cmdline", help="replace the kernel command line")
    args = parser.parse_args()

    label = args.from_combined.name if args.from_combined else args.os_boot.name
    data = read_android_boot(args.from_combined or args.os_boot, label)
    if args.from_combined is not None:
        data = extract_os_boot(data, label)

    output = convert(data, label, args.cmdline)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(output)
    report(args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
