#!/usr/bin/env python3
"""Validate JZ07U_V10 images and optionally emit a 9008 rawprogram XML."""

import argparse
import hashlib
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

MIB = 1024 * 1024
BOOT_LBA = 396384
BOOT_SECTORS = 32768                 # stock boot partition: 16 MiB
BOOT_PARTITION_SIZE = BOOT_SECTORS * 512
LK2ND_OFFSET = 512 * 1024
QHYPTUB_SIZE = 4 * 1024
QHYPTUB_OFFSET = LK2ND_OFFSET - QHYPTUB_SIZE
QHYPTUB_MAGIC = (0x6275747370796871).to_bytes(8, "little")
LK2ND_PAYLOAD_LIMIT = LK2ND_OFFSET - QHYPTUB_SIZE
SYSTEM_LBA = 429152
SYSTEM_SECTORS = 1638400             # 800 MiB
ROOTFS_MIB = 800
EXPECTED_ROOT = "root=/dev/mmcblk0p23"
FLASH_FILES = {
    "boot.img", "system.img", "rawprogram.xml", "fastboot.exe", "adb.exe",
    "AdbWinApi.dll", "AdbWinUsbApi.dll", "edl_config.json",
    "刷入JZ07U_V10.bat", "jz07uv10-flash.ps1", "JZ07UV10-FLASH.md",
}

# Stable manifest names for the complete functional closure of the JZ07U_V10
# network/VPN/RNDIS profile. Shared-library ABI names (for example
# libubox20260313) are intentionally excluded: their suffix changes when feeds
# are updated and does not indicate a missing functional dependency.
REQUIRED_PACKAGES = {
    "adb",
    "android-tools-adbd",
    "bash",
    "gc",
    "ip6tables-extra",
    "ip6tables-nft",
    "iptables-mod-conntrack-extra",
    "iptables-mod-extra",
    "iptables-mod-ipopt",
    "iptables-mod-ipsec",
    "iptables-mod-physdev",
    "iptables-mod-socket",
    "iptables-mod-tproxy",
    "iptables-nft",
    "iw",
    "jz07uv10-powerd",
    "kmod-br-netfilter",
    "kmod-cfg80211",
    "kmod-crypto-acompress",
    "kmod-crypto-aead",
    "kmod-crypto-authenc",
    "kmod-crypto-cbc",
    "kmod-crypto-chacha20poly1305",
    "kmod-crypto-crc32c",
    "kmod-crypto-ctr",
    "kmod-crypto-deflate",
    "kmod-crypto-des",
    "kmod-crypto-ecb",
    "kmod-crypto-ecdh",
    "kmod-crypto-echainiv",
    "kmod-crypto-gcm",
    "kmod-crypto-geniv",
    "kmod-crypto-gf128",
    "kmod-crypto-ghash",
    "kmod-crypto-hash",
    "kmod-crypto-hmac",
    "kmod-crypto-kpp",
    "kmod-crypto-lib-chacha20",
    "kmod-crypto-lib-chacha20poly1305",
    "kmod-crypto-lib-curve25519",
    "kmod-crypto-lib-poly1305",
    "kmod-crypto-manager",
    "kmod-crypto-md5",
    "kmod-crypto-null",
    "kmod-crypto-rng",
    "kmod-crypto-seqiv",
    "kmod-crypto-sha1",
    "kmod-crypto-sha256",
    "kmod-crypto-sha3",
    "kmod-crypto-sha512",
    "kmod-fs-configfs",
    "kmod-gre",
    "kmod-gre6",
    "kmod-ip6-tunnel",
    "kmod-ip6tables",
    "kmod-ip6tables-extra",
    "kmod-ipsec",
    "kmod-ipsec4",
    "kmod-ipsec6",
    "kmod-ipt-conntrack",
    "kmod-ipt-conntrack-extra",
    "kmod-ipt-core",
    "kmod-ipt-extra",
    "kmod-ipt-ipopt",
    "kmod-ipt-ipsec",
    "kmod-ipt-physdev",
    "kmod-ipt-socket",
    "kmod-ipt-tproxy",
    "kmod-iptunnel",
    "kmod-iptunnel4",
    "kmod-iptunnel6",
    "kmod-lib-crc32c",
    "kmod-lib-zlib-deflate",
    "kmod-lib-zlib-inflate",
    "kmod-mac80211",
    "kmod-mii",
    "kmod-nat46",
    "kmod-nf-conncount",
    "kmod-nf-conntrack",
    "kmod-nf-ipt",
    "kmod-nf-ipt6",
    "kmod-nf-log",
    "kmod-nf-log6",
    "kmod-nf-nat",
    "kmod-nf-reject",
    "kmod-nf-reject6",
    "kmod-nf-socket",
    "kmod-nf-tproxy",
    "kmod-nfnetlink",
    "kmod-nft-compat",
    "kmod-nft-core",
    "kmod-nft-socket",
    "kmod-nft-tproxy",
    "kmod-nft-xfrm",
    "kmod-nls-base",
    "kmod-qcom-rproc-wcnss",
    "kmod-sit",
    "kmod-tun",
    "kmod-udptunnel4",
    "kmod-udptunnel6",
    "kmod-usb-common",
    "kmod-usb-core",
    "kmod-usb-gadget",
    "kmod-usb-gadget-eth",
    "kmod-usb-gadget-functionfs",
    "kmod-usb-gadget-mass-storage",
    "kmod-usb-gadget-ncm",
    "kmod-usb-gadget-serial",
    "kmod-usb-lib-composite",
    "kmod-usb-net",
    "kmod-usb-net-cdc-ether",
    "kmod-usb-net-rndis",
    "kmod-wcn36xx",
    "kmod-wireguard",
    "libusbgx",
    "luci-proto-modemmanager",
    "luci-theme-argon",
    "modemmanager",
    "nftables-json",
    "openstick-tweaks",
    "qcom-msm8916-modem-openstick-jz07uv10-firmware",
    "qcom-msm8916-openstick-jz07uv10-wcnss-firmware",
    "qcom-msm8916-wcnss-openstick-jz07uv10-nv",
    "qmi-modem-410-init",
    "rmtfs",
    "wpad-basic-openssl",
    "xtables-nft",
}


def boot_header(path, errors, offset=0):
    data = path.read_bytes()
    if len(data) < offset + 2048:
        errors.append(f"{path}: truncated Android boot image at offset {offset}")
        return None
    image = data[offset:]
    if image[:8] != b"ANDROID!":
        errors.append(f"{path}: no Android boot header at offset {offset}")
        return None
    fields = struct.unpack_from("<10I", image, 8)
    cmdline = image[64:576].split(b"\0", 1)[0].decode(errors="replace")
    return data, fields, cmdline


def validate_os_boot(path, errors, deep=False):
    parsed = boot_header(path, errors, LK2ND_OFFSET)
    if parsed is None:
        return
    data, fields, cmdline = parsed
    kernel_addr = fields[1]
    page_size = fields[7]
    if kernel_addr != 0x80008000:
        errors.append(f"{path}: kernel_addr={kernel_addr:#x}, expected 0x80008000")
    if page_size != 2048:
        errors.append(f"{path}: page_size={page_size}, expected 2048")
    if EXPECTED_ROOT not in cmdline.split():
        errors.append(f"{path}: cmdline must contain {EXPECTED_ROOT}; actual: {cmdline}")
    os_boot_size = len(data) - LK2ND_OFFSET
    if os_boot_size > BOOT_PARTITION_SIZE - LK2ND_OFFSET:
        errors.append(
            f"{path}: {os_boot_size} bytes exceeds boot+512KiB region "
            f"({BOOT_PARTITION_SIZE - LK2ND_OFFSET} bytes)"
        )
    if deep:
        validate_boot_dtb(data, fields, errors)


def read_cstring(data, offset):
    end = data.index(0, offset)
    return data[offset:end].decode(errors="replace"), end + 1


def validate_boot_dtb(data, fields, errors):
    kernel_size, page_size = fields[0], fields[7]
    start = LK2ND_OFFSET + page_size
    kernel = data[start:start + kernel_size]
    try:
        compressed = zlib.decompressobj(31)
        compressed.decompress(kernel)
        compressed.flush()
        dtb = compressed.unused_data if compressed.eof else b""
    except zlib.error:
        dtb = b""
    if len(dtb) < 40 or dtb[:4] != b"\xd0\x0d\xfe\xed":
        errors.append("OS boot: missing DTB appended after the gzip kernel")
        return
    validate_fdt_payload(dtb, errors, "OS boot appended")


def validate_fdt_payload(dtb, errors, label, require_power_leds=False):
    if len(dtb) < 40 or dtb[:4] != b"\xd0\x0d\xfe\xed":
        errors.append(f"{label}: payload is not an FDT (flattened device tree)")
        return

    try:
        magic, total, struct_start, strings_start, _, _, _, _, strings_size, struct_size = \
            struct.unpack_from(">10I", dtb, 0)
        if magic != 0xD00DFEED or total > len(dtb):
            raise ValueError("invalid FDT header")
        strings = dtb[strings_start:strings_start + strings_size]
        position = struct_start
        struct_end = struct_start + struct_size
        stack = []
        properties = {}
        while position < struct_end:
            token = struct.unpack_from(">I", dtb, position)[0]
            position += 4
            if token == 1:  # FDT_BEGIN_NODE
                name, position = read_cstring(dtb, position)
                position = (position + 3) & ~3
                stack.append(name)
            elif token == 2:  # FDT_END_NODE
                stack.pop()
            elif token == 3:  # FDT_PROP
                length, name_offset = struct.unpack_from(">II", dtb, position)
                position += 8
                name, _ = read_cstring(strings, name_offset)
                path = "/" + "/".join(part for part in stack if part)
                properties[(path, name)] = dtb[position:position + length]
                position = (position + length + 3) & ~3
            elif token == 4:  # FDT_NOP
                continue
            elif token == 9:  # FDT_END
                break
            else:
                raise ValueError(f"unknown FDT token {token}")
    except (IndexError, struct.error, ValueError) as error:
        errors.append(f"{label}: invalid DTB structure: {error}")
        return

    def text(path, name):
        return properties.get((path, name), b"").rstrip(b"\0").decode(errors="replace")

    if text("/", "model") != "JZ07U_V10 4G Modem Stick":
        errors.append(f"{label} DTB: unexpected JZ07 model")
    compatible = properties.get(("/", "compatible"), b"").split(b"\0")
    if b"thwc,jz07uv10" not in compatible or b"qcom,msm8916" not in compatible:
        errors.append(f"{label} DTB: missing thwc,jz07uv10/qcom,msm8916 compatible")
    mmc_path = text("/aliases", "mmc0")
    if mmc_path != "/soc@0/mmc@7824900":
        errors.append(f"{label} DTB: mmc0 alias is {mmc_path!r}")
        return
    if text(mmc_path, "status") != "okay":
        errors.append(f"{label} DTB: {mmc_path} eMMC is not enabled")
    if properties.get((mmc_path, "bus-width")) != struct.pack(">I", 8):
        errors.append(f"{label} DTB: {mmc_path} eMMC is not 8-bit")
    for name in ("non-removable", "vmmc-supply", "vqmmc-supply"):
        if (mmc_path, name) not in properties:
            errors.append(f"{label} DTB: {mmc_path} missing {name}")
    if require_power_leds:
        tlmm = properties.get(("/soc@0/pinctrl@1000000", "phandle"))
        leds = {path for path, _ in properties if path.startswith("/leds/")}
        if (text("/leds", "compatible") != "gpio-leds" or
                leds != {"/leds/led-r", "/leds/led-g"} or not tlmm or len(tlmm) != 4):
            errors.append(f"{label} DTB: expected exactly two TLMM power LEDs")
            return
        for node, pin, color in (("led-r", 114, 1), ("led-g", 115, 2)):
            path = f"/leds/{node}"
            if (properties.get((path, "gpios")) != tlmm + struct.pack(">II", pin, 0) or
                    properties.get((path, "color")) != struct.pack(">I", color) or
                    text(path, "function") != "power"):
                errors.append(f"{label} DTB: {path} is not the expected power LED on GPIO {pin}")
        if text("/leds/led-g", "linux,default-trigger") != "timer":
            errors.append(f"{label} DTB: green power LED is missing the timer trigger")


def validate_uboot_boot(path, errors, deep=False, require_power_leds=False):
    """Validate a standalone U-Boot-chain boot image.

    The layout U-Boot boots is the one the rescue image proved on hardware:
    an Android v0 header at offset 0, the gzip kernel stream in the kernel
    area, and the device tree in the second-stage area.  A combined lk2nd
    image here would boot lk2nd and reset with "FDT and ATAGS support not
    compiled in".
    """
    parsed = boot_header(path, errors)
    if parsed is None:
        return
    data, fields, cmdline = parsed
    kernel_size, kernel_addr, second_size, page_size, header_version = (
        fields[0], fields[1], fields[4], fields[7], fields[8],
    )
    if kernel_addr != 0x80008000:
        errors.append(f"{path}: kernel_addr={kernel_addr:#x}, expected 0x80008000")
    if page_size != 2048:
        errors.append(f"{path}: page_size={page_size}, expected 2048")
    if header_version != 0:
        errors.append(f"{path}: header version {header_version}, expected 0")
    if EXPECTED_ROOT not in cmdline.split():
        errors.append(f"{path}: cmdline must contain {EXPECTED_ROOT}; actual: {cmdline}")
    if len(data) > BOOT_PARTITION_SIZE:
        errors.append(
            f"{path}: {len(data)} bytes exceeds the "
            f"{BOOT_PARTITION_SIZE // (1024 * 1024)} MiB boot partition"
        )
    if second_size == 0:
        errors.append(
            f"{path}: empty second stage; U-Boot needs the DTB there, a kernel "
            "area alone resets with \"FDT and ATAGS support not compiled in\""
        )

    kernel_start = page_size
    if kernel_start + kernel_size > len(data):
        errors.append(f"{path}: kernel extends beyond the file end")
        return
    kernel = data[kernel_start:kernel_start + kernel_size]
    try:
        decoder = zlib.decompressobj(31)
        image = decoder.decompress(kernel) + decoder.flush()
        if not decoder.eof or decoder.unused_data:
            raise ValueError("trailing data after the gzip stream")
    except zlib.error as error:
        errors.append(f"{path}: kernel area is not a gzip stream: {error}")
        return
    except ValueError as error:
        errors.append(f"{path}: kernel area is not a plain gzip stream: {error}")
        return
    if len(image) < 0x3C or image[0x38:0x3C] != b"ARM\x64":
        errors.append(f"{path}: kernel does not decompress to an ARM64 Image")
        return

    if second_size == 0:
        return
    second_start = kernel_start + ((kernel_size + page_size - 1) // page_size) * page_size
    if second_start + second_size > len(data):
        errors.append(f"{path}: second stage extends beyond the file end")
        return
    dtb = data[second_start:second_start + second_size]
    if len(dtb) < 40 or dtb[:4] != b"\xd0\x0d\xfe\xed":
        errors.append(f"{path}: second stage does not carry an FDT")
        return
    if deep or require_power_leds:
        validate_fdt_payload(dtb, errors, str(path), require_power_leds)


def validate_lk2nd(path, errors):
    parsed = boot_header(path, errors)
    if parsed is None:
        return
    data, fields, _ = parsed
    if fields[1] != 0x80008000:
        errors.append(f"{path}: lk2nd kernel_addr={fields[1]:#x}, expected 0x80008000")
    if len(data) > LK2ND_PAYLOAD_LIMIT:
        errors.append(
            f"{path}: lk2nd is {len(data)} bytes, larger than the "
            f"{LK2ND_PAYLOAD_LIMIT}-byte payload limit (512 KiB minus qhypstub slot)"
        )


def validate_qhypstub(path, errors):
    data = path.read_bytes()
    if len(data) != QHYPTUB_SIZE:
        errors.append(
            f"{path}: qhypstub is {len(data)} bytes, expected exactly "
            f"{QHYPTUB_SIZE} bytes"
        )
        return
    if not any(
        data[offset:offset + 8] == QHYPTUB_MAGIC
        for offset in range(0, QHYPTUB_SIZE, 8)
    ):
        errors.append(f"{path}: qhypstub has no aligned magic value")


def validate_combined_lk2nd(boot_path, lk2nd_path, errors):
    boot = boot_path.read_bytes()
    lk2nd = lk2nd_path.read_bytes()
    if len(boot) < len(lk2nd) or boot[:len(lk2nd)] != lk2nd:
        errors.append(
            f"{boot_path}: embedded lk2nd prefix does not match {lk2nd_path}"
        )


def validate_combined_qhypstub(boot_path, qhypstub_path, errors):
    boot = boot_path.read_bytes()
    qhypstub = qhypstub_path.read_bytes()
    embedded = boot[QHYPTUB_OFFSET:QHYPTUB_OFFSET + len(qhypstub)]
    if embedded != qhypstub:
        errors.append(
            f"{boot_path}: embedded qhypstub slot does not match {qhypstub_path}"
        )


def validate_ext4_superblock(path, errors):
    prefix = bytearray()
    output_offset = 0
    with path.open("rb") as stream:
        header = stream.read(28)
        if len(header) != 28:
            errors.append(f"{path}: cannot read sparse header for ext4 validation")
            return
        _, _, _, _, _, block_size, _, chunks, _ = struct.unpack("<I4H4I", header)
        for _ in range(chunks):
            raw = stream.read(12)
            if len(raw) != 12:
                break
            kind, _, chunk_blocks, _ = struct.unpack("<2H2I", raw)
            output_size = chunk_blocks * block_size
            if kind == 0xCAC1:
                take = min(output_size, max(0, 2048 - output_offset))
                if take:
                    prefix.extend(stream.read(take))
                stream.seek(output_size - take, 1)
            elif kind == 0xCAC2:
                fill = stream.read(4)
                take = min(output_size, max(0, 2048 - output_offset))
                if take:
                    prefix.extend((fill * ((take + 3) // 4))[:take])
            elif kind == 0xCAC3:
                take = min(output_size, max(0, 2048 - output_offset))
                if take:
                    prefix.extend(bytes(take))
            else:
                stream.seek(4, 1)
            output_offset += output_size
            if output_offset >= 2048:
                break
    if len(prefix) < 2048 or struct.unpack_from("<H", prefix, 1024 + 56)[0] != 0xEF53:
        errors.append(f"{path}: expanded image has no valid ext4 superblock")
        return
    block_log = struct.unpack_from("<I", prefix, 1024 + 24)[0]
    blocks_lo = struct.unpack_from("<I", prefix, 1024 + 4)[0]
    blocks_hi = struct.unpack_from("<I", prefix, 1024 + 0x150)[0]
    ext4_size = (blocks_lo + (blocks_hi << 32)) * (1024 << block_log)
    if ext4_size != ROOTFS_MIB * MIB:
        errors.append(
            f"{path}: ext4 filesystem size is {ext4_size / MIB:.0f} MiB, "
            f"expected {ROOTFS_MIB} MiB"
        )


def validate_sparse(path, errors, deep=False):
    length = path.stat().st_size
    with path.open("rb") as stream:
        header = stream.read(28)
        if len(header) != 28:
            errors.append(f"{path}: truncated sparse header")
            return
        magic, major, minor, file_hdr, chunk_hdr, block_size, blocks, chunks, _ = \
            struct.unpack("<I4H4I", header)
        if magic != 0xED26FF3A or (major, minor) != (1, 0):
            errors.append(f"{path}: unsupported Android sparse header")
            return
        if file_hdr != 28 or chunk_hdr != 12 or block_size == 0:
            errors.append(f"{path}: invalid sparse geometry")
            return
        total_blocks = 0
        for index in range(chunks):
            raw = stream.read(12)
            if len(raw) != 12:
                errors.append(f"{path}: truncated sparse chunk {index}")
                return
            kind, _, chunk_blocks, total_size = struct.unpack("<2H2I", raw)
            if kind == 0xCAC1:       # CHUNK_TYPE_RAW
                payload = chunk_blocks * block_size
            elif kind == 0xCAC2:     # CHUNK_TYPE_FILL
                payload = 4
            elif kind == 0xCAC3:     # CHUNK_TYPE_DONT_CARE
                payload = 0
            elif kind == 0xCAC4:     # CHUNK_TYPE_CRC32
                payload = 4
            else:
                errors.append(f"{path}: unknown sparse chunk type {kind:#x}")
                return
            if total_size != 12 + payload:
                errors.append(f"{path}: invalid sparse chunk size at index {index}")
                return
            if stream.tell() + payload > length:
                errors.append(f"{path}: truncated sparse chunk payload at index {index}")
                return
            total_blocks += chunk_blocks
            if total_blocks > blocks:
                errors.append(f"{path}: sparse chunks exceed declared block count")
                return
            stream.seek(payload, 1)
        if total_blocks != blocks:
            errors.append(f"{path}: sparse block count mismatch")
            return
        # OpenWrt appends fwtool metadata after the declared sparse chunks.
    expanded = blocks * block_size
    if expanded != ROOTFS_MIB * MIB:
        errors.append(
            f"{path}: expanded rootfs is {expanded / MIB:.0f} MiB, "
            f"expected {ROOTFS_MIB} MiB (system capacity 800 MiB)"
        )
    elif deep:
        validate_ext4_superblock(path, errors)


FORBIDDEN_PACKAGES = {
    "luci-theme-liquid",
    "rootfs-resizer",
}


def validate_manifest(path, errors):
    packages = {
        line.split(" - ", 1)[0]
        for line in path.read_text().splitlines()
        if " - " in line
    }
    for name in sorted(REQUIRED_PACKAGES - packages):
        errors.append(f"{path}: required package missing: {name}")
    for name in sorted(FORBIDDEN_PACKAGES & packages):
        errors.append(f"{path}: forbidden package present: {name}")


def validate_kernel_config(path, errors):
    required = {
        "CONFIG_BATTERY_PM8916_BMS_VM": "y",
        "CONFIG_CHARGER_PM8916_LBC": "y",
        "CONFIG_INPUT_EVDEV": "y",
        "CONFIG_INPUT_PM8941_PWRKEY": "y",
        "CONFIG_LEDS_GPIO": "y",
        "CONFIG_LEDS_TRIGGER_TIMER": "y",
        "CONFIG_USB_ETH_RNDIS": "y",
        "CONFIG_USB_FUNCTIONFS_RNDIS": "y",
    }
    values = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            values[key] = value
    for key, expected in required.items():
        if values.get(key) != expected:
            errors.append(f"{path}: {key}={values.get(key, '<missing>')}, expected {expected}")


def validate_gpt(path, errors):
    data = path.read_bytes()
    if len(data) < 34 * 512 or data[512:520] != b"EFI PART":
        errors.append(f"{path}: missing valid primary GPT header")
        return
    entry_lba = struct.unpack_from("<Q", data, 512 + 72)[0]
    entry_count = struct.unpack_from("<I", data, 512 + 80)[0]
    entry_size = struct.unpack_from("<I", data, 512 + 84)[0]
    if entry_size < 128 or entry_size % 8 or entry_count < 23:
        errors.append(f"{path}: invalid GPT partition entry geometry")
        return
    entries_end = entry_lba * 512 + entry_count * entry_size
    if entries_end > len(data):
        errors.append(f"{path}: truncated GPT partition entries")
        return

    expected = {
        22: ("boot", BOOT_LBA, BOOT_SECTORS),
        23: ("system", SYSTEM_LBA, SYSTEM_SECTORS),
    }
    for number, (label, first_lba, sectors) in expected.items():
        offset = entry_lba * 512 + (number - 1) * entry_size
        entry = data[offset:offset + entry_size]
        actual_label = entry[56:128].decode("utf-16le", errors="replace").rstrip("\0")
        actual_first, actual_last = struct.unpack_from("<QQ", entry, 32)
        if actual_label != label:
            errors.append(
                f"{path}: p{number} label is {actual_label!r}, expected {label!r}"
            )
        if actual_first != first_lba or actual_last - actual_first + 1 != sectors:
            errors.append(
                f"{path}: p{number} {label} sectors are {actual_first}..{actual_last}, "
                f"expected start {first_lba} with {sectors} sectors"
            )


def program(filename, label, start, sectors, sparse):
    return ET.Element("program", {
        "SECTOR_SIZE_IN_BYTES": "512",
        "file_sector_offset": "0",
        "filename": filename,
        "label": label,
        "num_partition_sectors": str(sectors),
        "physical_partition_number": "0",
        "size_in_KB": str(sectors / 2),
        "sparse": "true" if sparse else "false",
        "start_byte_hex": hex(start * 512),
        "start_sector": str(start),
    })


def rawprogram_entries(boot, system):
    return [program(boot.name, "boot", BOOT_LBA, BOOT_SECTORS, False),
            program(system.name, "system", SYSTEM_LBA, SYSTEM_SECTORS, True)]


def write_rawprogram(output, boot, system):
    root = ET.Element("data")
    root.append(ET.Comment(" JZ07U_V10 stock GPT; no GPT/patch entries. "))
    root.extend(rawprogram_entries(boot, system))
    ET.indent(root, space="  ")
    output.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(output, encoding="utf-8", xml_declaration=True)


def validate_rawprogram(path, boot, system):
    root = ET.parse(path).getroot()
    expected = rawprogram_entries(boot, system)
    if (root.tag != "data" or not boot.is_file() or not system.is_file() or
            [(entry.tag, entry.attrib) for entry in root] !=
            [(entry.tag, entry.attrib) for entry in expected] or
            any(len(entry) for entry in root)):
        raise ValueError(f"{path}: expected exactly the p22 boot and p23 sparse system writes")


def write_flash_zip(stage, output):
    entries = {path.name: path for path in stage.iterdir()}
    if entries.keys() != FLASH_FILES or any(not path.is_file() or path.is_symlink()
                                             for path in entries.values()):
        raise ValueError(f"{stage}: missing {sorted(FLASH_FILES - entries.keys())}, "
                         f"extra {sorted(entries.keys() - FLASH_FILES)} or non-regular file")
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".zip.part", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in sorted(entries):
                archive.write(entries[name], name)
            sums = []
            for name in ("boot.img", "system.img"):
                with entries[name].open("rb") as image:
                    sums.append(f"{hashlib.file_digest(image, 'sha256').hexdigest()}  {name}\n")
            archive.writestr("SHA256SUMS", "".join(sums))
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def write_diagnostic_rawprograms(output_dir, system, lk2nd):
    output_dir.mkdir(parents=True, exist_ok=True)
    variants = {
        "rawprogram-system-sparse.xml": [
            program(system.name, "system", SYSTEM_LBA, SYSTEM_SECTORS, True)
        ],
        "rawprogram-system-raw.xml": [
            program("system.raw.img", "system", SYSTEM_LBA, SYSTEM_SECTORS, False)
        ],
    }
    if lk2nd:
        variants["rawprogram-lk2nd.xml"] = [
            program(lk2nd.name, "boot", BOOT_LBA, BOOT_SECTORS, False)
        ]
        variants["rawprogram-openwrt-boot.xml"] = [program(
            "openwrt-boot.img", "boot", BOOT_LBA + LK2ND_OFFSET // 512,
            BOOT_SECTORS - LK2ND_OFFSET // 512, False,
        )]
    for filename, programs in variants.items():
        root = ET.Element("data")
        root.append(ET.Comment(" JZ07U_V10 stock GPT; diagnostic single-image write; no GPT/patch entries. "))
        root.extend(programs)
        ET.indent(root, space="  ")
        ET.ElementTree(root).write(
            output_dir / filename,
            encoding="utf-8",
            xml_declaration=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boot", type=Path, required=True)
    parser.add_argument("--system", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument(
        "--boot-only",
        action="store_true",
        help="check the boot image alone; the other images are not needed",
    )
    parser.add_argument("--kernel-config", type=Path)
    parser.add_argument("--lk2nd", type=Path)
    parser.add_argument("--qhypstub", type=Path)
    parser.add_argument("--lk2nd-combined", type=Path)
    parser.add_argument("--rawprogram-out", type=Path)
    parser.add_argument("--flash-zip", type=Path, help="write a flat flash ZIP from the image directory")
    parser.add_argument("--deep-validation", action="store_true")
    parser.add_argument("--gpt", type=Path, help="stock GPT image required by --deep-validation")
    parser.add_argument("--diagnostics-out", type=Path)
    args = parser.parse_args()
    errors = []
    if args.boot_only:
        # The upgrade helper holds nothing but the boot image, so this
        # mode checks exactly that: the format U-Boot boots from, the
        # kernel address and the command line.
        validate_uboot_boot(args.boot, errors, deep=args.deep_validation)
        if errors:
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
            return 1
        print("OK: boot image matches the U-Boot boot layout")
        print("NOTE: static validation is not evidence of successful hardware boot")
        return 0
    missing = [
        name
        for name, value in (
            ("--system", args.system),
            ("--manifest", args.manifest),
        )
        if value is None
    ]
    if missing:
        parser.error("the following arguments are required: " + ", ".join(missing))
    if args.lk2nd_combined and not (args.lk2nd and args.qhypstub):
        parser.error("--lk2nd-combined requires --lk2nd and --qhypstub")
    if args.flash_zip:
        if not args.deep_validation or not args.kernel_config:
            parser.error("--flash-zip requires --deep-validation and --kernel-config")
        if (not args.rawprogram_out or args.rawprogram_out.parent != args.boot.parent or
                args.system.parent != args.boot.parent):
            parser.error("--flash-zip requires images and --rawprogram-out in the same directory")
    if args.deep_validation and args.gpt is None:
        errors.append("--deep-validation requires --gpt")
    if args.gpt is not None:
        validate_gpt(args.gpt, errors)
    validate_uboot_boot(args.boot, errors, deep=args.deep_validation,
                        require_power_leds=bool(args.flash_zip))
    validate_sparse(args.system, errors, deep=args.deep_validation)
    validate_manifest(args.manifest, errors)
    if args.kernel_config:
        validate_kernel_config(args.kernel_config, errors)
    if args.lk2nd:
        validate_lk2nd(args.lk2nd, errors)
    if args.qhypstub:
        validate_qhypstub(args.qhypstub, errors)
    if args.lk2nd_combined:
        validate_os_boot(args.lk2nd_combined, errors, deep=args.deep_validation)
        validate_combined_lk2nd(args.lk2nd_combined, args.lk2nd, errors)
        validate_combined_qhypstub(args.lk2nd_combined, args.qhypstub, errors)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    if args.rawprogram_out:
        write_rawprogram(args.rawprogram_out, args.boot, args.system)
        print(f"OK: wrote {args.rawprogram_out}")
    if args.flash_zip:
        try:
            validate_rawprogram(args.rawprogram_out, args.boot, args.system)
            write_flash_zip(args.boot.parent, args.flash_zip)
        except (ET.ParseError, OSError, ValueError) as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return 1
        print(f"OK: wrote {args.flash_zip}")
    if args.diagnostics_out:
        write_diagnostic_rawprograms(
            args.diagnostics_out,
            args.system,
            args.lk2nd,
        )
        print(f"OK: wrote diagnostic rawprograms to {args.diagnostics_out}")
    if args.deep_validation:
        print("OK: JZ07U_V10 images match the supplied stock GPT and deep static checks")
        print("DEEP: DTB model/compatible/mmc0 and ext4 superblock validated")
    else:
        print("OK: JZ07U_V10 images match configured layout constants; GPT/deep checks not run")
    print("NOTE: static validation is not evidence of successful hardware boot")
    return 0


if __name__ == "__main__":
    sys.exit(main())
