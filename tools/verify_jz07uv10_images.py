#!/usr/bin/env python3
"""Validate JZ07U_V10 images and optionally emit a 9008 rawprogram XML."""

import argparse
import struct
import sys
import xml.etree.ElementTree as ET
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
ROOTFS_MIB = 768
EXPECTED_ROOT = "root=/dev/mmcblk0p23"

# Stable manifest names for the complete functional closure of the JZ07U_V10
# network/VPN/RNDIS profile. Shared-library ABI names (for example
# libubox20260313) are intentionally excluded: their suffix changes when feeds
# are updated and does not indicate a missing functional dependency.
REQUIRED_PACKAGES = {
    "adb",
    "android-tools-adbd",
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
    "kmod-br-netfilter",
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
    "kmod-wireguard",
    "libusbgx",
    "luci-theme-liquid",
    "modemmanager",
    "nftables-json",
    "openstick-tweaks",
    "qcom-msm8916-modem-openstick-jz07uv10-firmware",
    "qcom-msm8916-openstick-jz07uv10-wcnss-firmware",
    "qcom-msm8916-wcnss-openstick-jz07uv10-nv",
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


def validate_os_boot(path, errors):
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


def validate_sparse(path, errors):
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
            total_blocks += chunk_blocks
            if total_blocks > blocks:
                errors.append(f"{path}: sparse chunks exceed declared block count")
                return
            stream.seek(payload, 1)
        if total_blocks != blocks:
            errors.append(f"{path}: sparse block count mismatch")
            return
    expanded = blocks * block_size
    if expanded != ROOTFS_MIB * MIB:
        errors.append(
            f"{path}: expanded rootfs is {expanded / MIB:.0f} MiB, "
            f"expected {ROOTFS_MIB} MiB (system capacity 800 MiB)"
        )


def validate_manifest(path, errors):
    packages = {
        line.split(" - ", 1)[0]
        for line in path.read_text().splitlines()
        if " - " in line
    }
    for name in sorted(REQUIRED_PACKAGES - packages):
        errors.append(f"{path}: required package missing: {name}")


def validate_kernel_config(path, errors):
    required = {
        "CONFIG_BATTERY_PM8916_BMS_VM": "y",
        "CONFIG_CHARGER_PM8916_LBC": "y",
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


def write_rawprogram(output, boot, system):
    root = ET.Element("data")
    root.append(ET.Comment(" JZ07U_V10 stock GPT; no GPT/patch entries. "))
    root.append(ET.Comment(" boot.img contains lk2nd at 0 and OpenWrt boot at +512 KiB. "))
    root.append(program(boot.name, "boot", BOOT_LBA, BOOT_SECTORS, False))
    root.append(program(system.name, "system", SYSTEM_LBA, SYSTEM_SECTORS, True))
    ET.indent(root, space="  ")
    output.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(output, encoding="utf-8", xml_declaration=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boot", type=Path, required=True)
    parser.add_argument("--system", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--kernel-config", type=Path)
    parser.add_argument("--lk2nd", type=Path, required=True)
    parser.add_argument("--qhypstub", type=Path, required=True)
    parser.add_argument("--rawprogram-out", type=Path)
    args = parser.parse_args()
    errors = []
    validate_os_boot(args.boot, errors)
    validate_sparse(args.system, errors)
    validate_manifest(args.manifest, errors)
    if args.kernel_config:
        validate_kernel_config(args.kernel_config, errors)
    validate_lk2nd(args.lk2nd, errors)
    validate_qhypstub(args.qhypstub, errors)
    validate_combined_lk2nd(args.boot, args.lk2nd, errors)
    validate_combined_qhypstub(args.boot, args.qhypstub, errors)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    if args.rawprogram_out:
        write_rawprogram(args.rawprogram_out, args.boot, args.system)
        print(f"OK: wrote {args.rawprogram_out}")
    print("OK: JZ07U_V10 images satisfy the combined lk2nd + stock-GPT system layout")
    return 0


if __name__ == "__main__":
    sys.exit(main())
