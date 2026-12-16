#!/usr/bin/env python3
"""Prepare and validate the minimal OpenWrt package set for JZ07U rescue.

The rescue image is downloaded by U-Boot through ``fastboot boot`` and must
remain below 32 MiB.  The regular JZ07U configuration contains LuCI, proxy
plugins, modem/WCNSS firmware and many unrelated packages.  This tool keeps
only the direct packages needed by the rescue rootfs; OpenWrt's dependency
``select`` rules restore their transitive dependencies during ``make
defconfig``.  The final configuration must match the reviewed allowlist
exactly, so unexpected upstream dependencies fail closed.

The rescue workflow must use OpenWrt core packages only: feed package
options can select unrelated dependencies even when their parent package is
disabled.  Run ``prepare`` before the first ``make defconfig``, ``prune`` after
it, then run ``make defconfig`` once more and finally run ``validate``.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path


TARGET_DEVICE = "CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-jz07uv10=y"

# Direct packages selected by the rescue rootfs.  Transitive dependencies are
# intentionally not listed here: Kconfig restores them from package metadata.
# uhttpd only declares ustream-ssl as a build dependency, so its installed
# mbedTLS provider must be selected explicitly.
DIRECT_PACKAGES = frozenset(
    {
        "base-files",
        "busybox",
        "ip-tiny",
        "libustream-mbedtls",
        "procd",
        "rpcd",
        "rpcd-mod-ucode",
        "uci",
        "uhttpd",
        "uhttpd-mod-ubus",
    }
)

# Exact package closure expected after the second `make defconfig`.  Keeping
# this allowlist small and explicit makes upstream dependency changes fail
# closed instead of silently growing the rescue rootfs.
ALLOWED_PACKAGES = frozenset(
    {
        "base-files",
        "busybox",
        "fstools",
        "fwtool",
        "ip-tiny",
        "jshn",
        "jsonfilter",
        "libblobmsg-json",
        "libc",
        "libgcc",
        "libjson-c",
        "libjson-script",
        "libmbedtls",
        "libnl-tiny",
        "libubox",
        "libubus",
        "libuci",
        "libucode",
        "libudebug",
        "libustream-mbedtls",
        "netifd",
        "openwrt-keyring",
        "procd",
        "procd-seccomp",
        "rpcd",
        "rpcd-mod-ucode",
        "ubox",
        "ubus",
        "ubusd",
        "uci",
        "ucode",
        "ucode-mod-fs",
        "ucode-mod-ubus",
        "ucode-mod-uci",
        "ucode-mod-uloop",
        "uhttpd",
        "uhttpd-mod-ubus",
        "usign",
    }
)

COMPRESSION_OPTIONS = (
    "NONE",
    "GZIP",
    "BZIP2",
    "LZMA",
    "LZO",
    "LZ4",
    "XZ",
    "ZSTD",
)

PACKAGE_LINE = re.compile(
    r"^(?:CONFIG_PACKAGE_(?P<enabled>[^=\s]+)=(?P<value>[ym])|"
    r"# CONFIG_PACKAGE_(?P<disabled>[^=\s]+) is not set)$"
)


class ConfigurationError(ValueError):
    """Raised when a rescue configuration invariant is not satisfied."""


def read_config(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def write_config(path: Path, lines: list[str]) -> None:
    temporary = path.with_name(path.name + ".rescue.tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temporary.replace(path)


def config_value(lines: list[str], symbol: str) -> str | None:
    prefix = f"{symbol}="
    disabled = f"# {symbol} is not set"
    for line in lines:
        if line == disabled:
            return "n"
        if line.startswith(prefix):
            return line[len(prefix) :]
    return None


def set_config_value(lines: list[str], symbol: str, value: str) -> list[str]:
    replacement = f"{symbol}={value}" if value != "n" else f"# {symbol} is not set"
    output: list[str] = []
    found = False
    for line in lines:
        if line.startswith(f"{symbol}=") or line == f"# {symbol} is not set":
            output.append(replacement)
            found = True
        else:
            output.append(line)
    if not found:
        output.append(replacement)
    return output


def prepare_config(lines: list[str]) -> list[str]:
    if TARGET_DEVICE not in lines:
        raise ConfigurationError(
            "rescue configuration requires the openstick-jz07uv10 target profile"
        )

    lines = set_config_value(lines, "CONFIG_TARGET_ROOTFS_INITRAMFS", "y")
    lines = set_config_value(lines, "CONFIG_TARGET_ROOTFS_INITRAMFS_SEPARATE", "n")
    lines = set_config_value(lines, "CONFIG_EXTERNAL_CPIO", '""')
    lines = set_config_value(lines, "CONFIG_TARGET_INITRAMFS_FORCE", "n")
    for option in COMPRESSION_OPTIONS:
        value = "y" if option == "GZIP" else "n"
        lines = set_config_value(
            lines, f"CONFIG_TARGET_INITRAMFS_COMPRESSION_{option}", value
        )
    return lines


def prune_packages(lines: list[str]) -> tuple[list[str], list[str]]:
    output: list[str] = []
    seen: set[str] = set()
    disabled: list[str] = []

    for line in lines:
        match = PACKAGE_LINE.match(line)
        if not match:
            output.append(line)
            continue

        name = match.group("enabled") or match.group("disabled")
        seen.add(name)
        if name in DIRECT_PACKAGES:
            output.append(f"CONFIG_PACKAGE_{name}=y")
        else:
            output.append(f"# CONFIG_PACKAGE_{name} is not set")
            disabled.append(name)

    for name in sorted(DIRECT_PACKAGES - seen):
        output.append(f"CONFIG_PACKAGE_{name}=y")

    return output, sorted(set(disabled))


def package_values(lines: list[str]) -> dict[str, str]:
    """Return every package symbol and its y/m/n state."""
    values: dict[str, str] = {}
    for line in lines:
        match = PACKAGE_LINE.match(line)
        if not match:
            continue
        name = match.group("enabled") or match.group("disabled")
        value = match.group("value") or "n"
        if name in values:
            raise ConfigurationError(
                f"package symbol {name} is duplicated in the configuration"
            )
        values[name] = value
    return values


def selected_packages(lines: list[str]) -> list[str]:
    return sorted(
        name for name, value in package_values(lines).items() if value in {"y", "m"}
    )


def validate_config(lines: list[str]) -> list[str]:
    if TARGET_DEVICE not in lines:
        raise ConfigurationError(
            "rescue configuration requires the openstick-jz07uv10 target profile"
        )
    if config_value(lines, "CONFIG_TARGET_ROOTFS_INITRAMFS") != "y":
        raise ConfigurationError("CONFIG_TARGET_ROOTFS_INITRAMFS must be y")
    separate = config_value(lines, "CONFIG_TARGET_ROOTFS_INITRAMFS_SEPARATE")
    if separate not in {None, "n"}:
        raise ConfigurationError(
            "CONFIG_TARGET_ROOTFS_INITRAMFS_SEPARATE must be n for an embedded rootfs"
        )
    external_cpio = config_value(lines, "CONFIG_EXTERNAL_CPIO")
    if external_cpio not in {None, "", '""'}:
        raise ConfigurationError(
            "CONFIG_EXTERNAL_CPIO must be empty for the generated rescue rootfs"
        )
    initramfs_force = config_value(lines, "CONFIG_TARGET_INITRAMFS_FORCE")
    if initramfs_force not in {None, "n"}:
        raise ConfigurationError(
            "CONFIG_TARGET_INITRAMFS_FORCE must not be y for the rescue boot image"
        )
    per_device = config_value(lines, "CONFIG_TARGET_PER_DEVICE_ROOTFS")
    if per_device not in {None, "n"}:
        raise ConfigurationError(
            "CONFIG_TARGET_PER_DEVICE_ROOTFS must not be y for the rescue package set"
        )
    if config_value(lines, "CONFIG_TARGET_INITRAMFS_COMPRESSION_GZIP") != "y":
        raise ConfigurationError(
            "CONFIG_TARGET_INITRAMFS_COMPRESSION_GZIP must be y"
        )
    for option in COMPRESSION_OPTIONS:
        if option == "GZIP":
            continue
        if config_value(lines, f"CONFIG_TARGET_INITRAMFS_COMPRESSION_{option}") != "n":
            raise ConfigurationError(
                f"CONFIG_TARGET_INITRAMFS_COMPRESSION_{option} must be n"
            )

    values = package_values(lines)
    missing = sorted(package for package in ALLOWED_PACKAGES if values.get(package) != "y")
    if missing:
        raise ConfigurationError(
            "rescue configuration is missing required y packages: " + ", ".join(missing)
        )

    unexpected = sorted(
        name
        for name, value in values.items()
        if value in {"y", "m"} and name not in ALLOWED_PACKAGES
    )
    if unexpected:
        raise ConfigurationError(
            "rescue configuration contains packages outside the allowed closure: "
            + ", ".join(unexpected)
        )

    selected = selected_packages(lines)
    if set(selected) != ALLOWED_PACKAGES:
        raise ConfigurationError(
            "rescue package closure differs from the reviewed allowlist"
        )
    return selected


def command_prepare(args: argparse.Namespace) -> int:
    lines = read_config(args.config)
    lines = prepare_config(lines)
    write_config(args.config, lines)
    print(f"prepared={args.config}")
    return 0


def command_prune(args: argparse.Namespace) -> int:
    lines = read_config(args.config)
    lines = prepare_config(lines)
    lines, disabled = prune_packages(lines)
    write_config(args.config, lines)
    print(f"pruned={args.config}")
    print(f"disabled_package_count={len(disabled)}")
    print("direct_packages=" + ",".join(sorted(DIRECT_PACKAGES)))
    return 0


def command_validate(args: argparse.Namespace) -> int:
    selected = validate_config(read_config(args.config))
    print(f"validated={args.config}")
    print(f"selected_package_count={len(selected)}")
    print("selected_packages=" + ",".join(selected))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    for command in ("prepare", "prune", "validate"):
        subparser = subparsers.add_parser(command)
        subparser.add_argument("--config", type=Path, required=True)

    args = parser.parse_args()
    try:
        if args.command == "prepare":
            return command_prepare(args)
        if args.command == "prune":
            return command_prune(args)
        return command_validate(args)
    except (OSError, ConfigurationError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
