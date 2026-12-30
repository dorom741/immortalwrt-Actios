#!/usr/bin/env python3
"""The rootfs image must be built at the size of its partition.

p23 is 800 MiB, but the image used to be built at 768 MiB, so the board
grew the filesystem on first boot (rootfs-resizer) and rebooted.  That
online resize is exactly what corrupted the filesystem before: an ext4
bitmap that disagrees with the block descriptors cannot be repaired.

Building the image at the full partition size removes the resize, the
reboot, and the corruption risk in one step.
"""

import re
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG = PROJECT_ROOT / "config/jz07uv10.config"
VERIFY = PROJECT_ROOT / "tools/verify_jz07uv10_images.py"

PARTITION_MIB = 800


class ImageSizeTests(unittest.TestCase):
    """The image size and the rootfs resizer in the profile config."""

    @classmethod
    def setUpClass(cls):
        if not CONFIG.exists():
            return
        cls.config = CONFIG.read_text(encoding="utf-8")
        cls.verify = VERIFY.read_text(encoding="utf-8") if VERIFY.exists() else ""

    def setUp(self):
        if not CONFIG.exists():
            self.fail(f"missing {CONFIG}")

    def test_rootfs_is_built_at_the_partition_size(self):
        match = re.search(r"^CONFIG_TARGET_ROOTFS_PARTSIZE=(\d+)$", self.config, re.M)
        self.assertIsNotNone(match, "CONFIG_TARGET_ROOTFS_PARTSIZE is not set")
        self.assertEqual(int(match.group(1)), PARTITION_MIB)

    def test_rootfs_resizer_is_disabled(self):
        # The resizer grows the filesystem to the partition size on first
        # boot and reboots afterwards.  With the image at the partition
        # size there is nothing to grow, so the package is dropped --
        # and with it the online resize that corrupted the filesystem.
        self.assertIn("# CONFIG_PACKAGE_rootfs-resizer is not set", self.config)
        self.assertNotIn("CONFIG_PACKAGE_rootfs-resizer=y", self.config)

    def test_verify_tool_expects_the_same_size(self):
        match = re.search(r"^ROOTFS_MIB = (\d+)$", self.verify, re.M)
        self.assertIsNotNone(match, "ROOTFS_MIB is not defined in the verify tool")
        self.assertEqual(int(match.group(1)), PARTITION_MIB)

    def test_verify_tool_keeps_the_partition_capacity(self):
        # The partition stays 800 MiB; only the image grows to match it.
        match = re.search(r"^SYSTEM_SECTORS = (\d+)", self.verify, re.M)
        self.assertIsNotNone(match, "SYSTEM_SECTORS is not defined in the verify tool")
        self.assertEqual(int(match.group(1)), PARTITION_MIB * 2048)


if __name__ == "__main__":
    unittest.main()
