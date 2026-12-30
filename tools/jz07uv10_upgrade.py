#!/usr/bin/env python3
"""Upgrade a JZ07U_V10 from the host.

The board has 512 MiB of RAM, so the usual sysupgrade path -- write the
whole firmware image into /tmp and let the board flash itself -- cannot
work here: the rootfs image is 800 MiB.  The helper therefore does the
work from the host, in three steps:

    jz07uv10_upgrade.py backup    # pull the configuration off the board
    jz07uv10_upgrade.py flash     # write boot and/or system with fastboot
    jz07uv10_upgrade.py restore   # put the configuration back

What survives an upgrade and what does not:

  * The configuration (uci settings, in /etc/config) is backed up by
    sysupgrade -b and restored with sysupgrade -r, so it survives.
  * Packages installed with opkg afterwards do not: the rootfs is
    replaced by the flashed image.  Put them back with opkg install.

The boot image is checked with verify_jz07uv10_images.py before it is
written: a wrong boot image makes the board reset in a loop, and the
only way out is the serial console.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_HOST = "192.168.41.1"
REMOTE_BACKUP = "/tmp/jz07uv10-backup.tar.gz"


def backup_commands(host: str, out: Path) -> list[str]:
    """The commands that pull the configuration off the board."""
    return [
        f"ssh root@{host} 'sysupgrade -b {REMOTE_BACKUP}'",
        f"scp root@{host}:{REMOTE_BACKUP} {out}",
    ]


def restore_commands(host: str, archive: Path) -> list[str]:
    """The commands that put the configuration back on the board."""
    return [
        f"scp {archive} root@{host}:{REMOTE_BACKUP}",
        f"ssh root@{host} 'sysupgrade -r {REMOTE_BACKUP}'",
    ]


def flash_commands(
    boot: Path | None,
    system: Path | None,
    verify_tool: Path,
) -> list[str]:
    """The commands that write the images with fastboot."""
    commands: list[str] = []
    if boot is not None:
        commands.append(
            f"python3 {verify_tool} --boot-only --boot {boot}"
        )
        commands.append(f"fastboot flash boot {boot}")
    if system is not None:
        commands.append(f"fastboot flash system {system}")
    return commands


def run(command: str) -> int:
    """Run one command and return its exit status."""
    print(f"$ {command}", flush=True)
    try:
        return subprocess.call(command, shell=True)
    except OSError as error:
        print(f"cannot run {command}: {error}", file=sys.stderr)
        return 1


def flash_one(partition: str, image: Path) -> int:
    """Flash one partition.  A failure here stops the whole upgrade."""
    status = run(f"fastboot flash {partition} {image}")
    if status != 0:
        print(
            f"flashing {partition} failed, stopping: the board would boot "
            f"a new image against an old {'rootfs' if partition == 'system' else 'kernel'}",
            file=sys.stderr,
        )
        return 1
    return 0


def command_backup(args: argparse.Namespace) -> int:
    out = Path(args.out)
    for command in backup_commands(args.host, out):
        status = run(command)
        if status != 0:
            print(f"backup failed: {command}", file=sys.stderr)
            return status
    print(f"configuration backed up to {out}")
    return 0


def command_flash(args: argparse.Namespace) -> int:
    boot = Path(args.boot) if args.boot else None
    system = Path(args.system) if args.system else None
    if boot is None and system is None:
        print("nothing to flash: pass --boot and/or --system", file=sys.stderr)
        return 1
    for command in flash_commands(boot, system, Path(args.verify_tool)):
        if run(command) != 0:
            print(f"step failed: {command}", file=sys.stderr)
            return 1
    print("flashed; run 'fastboot reboot' or power the board")
    return 0


def command_restore(args: argparse.Namespace) -> int:
    archive = Path(args.archive)
    for command in restore_commands(args.host, archive):
        status = run(command)
        if status != 0:
            print(f"restore failed: {command}", file=sys.stderr)
            return status
    print("configuration restored")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default=DEFAULT_HOST, help="board address")
    subparsers = parser.add_subparsers(dest="command", required=True)

    backup = subparsers.add_parser("backup", help="pull the configuration off the board")
    backup.add_argument("--out", default="jz07uv10-backup.tar.gz")
    backup.set_defaults(func=command_backup)

    flash = subparsers.add_parser("flash", help="write boot and/or system with fastboot")
    flash.add_argument("--boot")
    flash.add_argument("--system")
    flash.add_argument("--verify-tool", default="tools/verify_jz07uv10_images.py")
    flash.set_defaults(func=command_flash)

    restore = subparsers.add_parser("restore", help="put the configuration back")
    restore.add_argument("--archive", default="jz07uv10-backup.tar.gz")
    restore.set_defaults(func=command_restore)

    args = parser.parse_args(argv)
    for tool in ("fastboot", "ssh", "scp"):
        if shutil.which(tool) is None:
            print(f"{tool} is not installed", file=sys.stderr)
            return 1
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
