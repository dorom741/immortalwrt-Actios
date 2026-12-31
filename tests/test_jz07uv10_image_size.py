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
WORKFLOW = PROJECT_ROOT / ".github/workflows/Build_高通410 imm.yml"

PARTITION_MIB = 800


class ImageSizeTests(unittest.TestCase):
    """The image size and the rootfs resizer in the profile config."""

    @classmethod
    def setUpClass(cls):
        if not CONFIG.exists():
            return
        cls.config = CONFIG.read_text(encoding="utf-8")
        cls.verify = VERIFY.read_text(encoding="utf-8") if VERIFY.exists() else ""
        cls.workflow = (
            WORKFLOW.read_text(encoding="utf-8") if WORKFLOW.exists() else ""
        )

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

    def test_the_ci_asserts_the_same_size(self):
        """The CI checks the built .config against a list of expected
        values, and it aborts the whole run when one of them is off.
        The rootfs size is in that list, so the value there has to be
        the one the profile builds -- otherwise the build succeeds and
        the packaging step kills it."""
        match = re.search(
            r"^\s*CONFIG_TARGET_ROOTFS_PARTSIZE=(\d+)$", self.workflow, re.M
        )
        self.assertIsNotNone(
            match, "the CI does not assert CONFIG_TARGET_ROOTFS_PARTSIZE"
        )
        self.assertEqual(
            int(match.group(1)),
            PARTITION_MIB,
            "the CI asserts a different rootfs size than the profile builds",
        )

    def test_every_ci_assertion_matches_the_profile(self):
        """The CI holds a list of .config values it insists on.  Each of
        them is a fact about the profile, so it lives in two places and
        can drift -- and when it does, the build itself succeeds and only
        the packaging step fails, an hour later.  A wrong rootfs size in
        that list is what broke the 800 MiB image."""
        listed = re.findall(r"^\s*(CONFIG_[A-Za-z0-9_]+=\S+)$", self.workflow, re.M)
        self.assertTrue(listed, "no .config assertions found in the CI workflow")
        for entry in listed:
            self.assertIn(
                entry,
                self.config,
                f"the CI asserts {entry}, but the profile does not set it",
            )

    def test_verify_tool_keeps_the_partition_capacity(self):
        # The partition stays 800 MiB; only the image grows to match it.
        match = re.search(r"^SYSTEM_SECTORS = (\d+)", self.verify, re.M)
        self.assertIsNotNone(match, "SYSTEM_SECTORS is not defined in the verify tool")
        self.assertEqual(int(match.group(1)), PARTITION_MIB * 2048)

    def test_resizer_absent_after_defconfig(self):
        # openstick-tweaks hard-depends on +rootfs-resizer, which makes
        # `make defconfig` silently re-enable rootfs-resizer=y even when
        # the profile marks it not set. Verify both the profile state,
        # the diy-part2 dependency removal, and the post-defconfig guard.
        self.assertIn("CONFIG_PACKAGE_openstick-tweaks=y", self.config)
        self.assertNotRegex(
            self.config, r"^CONFIG_PACKAGE_rootfs-resizer=[ym]$"
        )
        diy = (PROJECT_ROOT / "diy-part2.sh").read_text(encoding="utf-8")
        self.assertIn("openstick-tweaks/Makefile", diy)
        self.assertIn("+rootfs-resizer", diy)

        # Workflow must assert openstick-tweaks=y and absence of
        # rootfs-resizer right after make defconfig, and again against
        # the final manifest / rootfs.
        self.assertRegex(
            self.workflow,
            r"rootfs-resizer.*defconfig|Config defconfig[\s\S]*?rootfs-resizer",
        )
        self.assertIn("00_rootfs_resizer", self.workflow)

        # Execute the real diy-part2.sh against a seeded openstick-tweaks
        # Makefile when the upstream checkout is available locally.
        upstream_mk = (
            PROJECT_ROOT.parents[2]
            / "immortalwrt/feeds/openstick/utils/openstick-tweaks/Makefile"
        )
        if not upstream_mk.exists():
            return
        import subprocess
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mk_dir = root / "package/feeds/openstick/openstick-tweaks"
            mk_dir.mkdir(parents=True)
            (mk_dir / "Makefile").write_text(
                upstream_mk.read_text(encoding="utf-8"), encoding="utf-8"
            )
            (root / "package/feeds/openstick/android-tools").mkdir(parents=True)
            (root / "package/base-files/files/bin").mkdir(parents=True)
            (root / "package/base-files/files/bin/config_generate").write_text(
                "lan) ipad=${ipaddr:-\"192.168.1.1\"} ;;\n", encoding="utf-8"
            )
            (root / "package/base-files/files/etc").mkdir(parents=True)
            (root / "package/base-files/files/etc/passwd").write_text(
                "root:x:0:0:root:/root:/bin/ash\n"
                "nobody:*:65534:65534:nobody:/var:/bin/false\n",
                encoding="utf-8",
            )
            (root / "package/network/services/dnsmasq/files").mkdir(parents=True)
            (root / "package/network/services/dnsmasq/files/dhcp.conf").write_text(
                "config dhcp lan\n\toption interface\tlan\n", encoding="utf-8"
            )
            (root / "target/linux/msm89xx/dts").mkdir(parents=True)
            (root / "target/linux/msm89xx/image").mkdir(parents=True)
            (root / "files/etc/uci-defaults").mkdir(parents=True)
            (root / "files/etc/uci-defaults/40_luci-theme-liquid-default").write_text(
                "#!/bin/sh\n", encoding="utf-8"
            )
            (root / "files/etc/init.d").mkdir(parents=True)
            (root / "files/etc/init.d/jz07uv10-time-floor").write_text(
                'TIME_FLOOR="__JZ07UV10_TIME_FLOOR__"\ndate -s @"$TIME_FLOOR"\n',
                encoding="utf-8",
            )
            (root / "files/www").mkdir(parents=True)
            (root / "files/www/index.html").write_text("guide", encoding="utf-8")
            (root / "files/www/content.json").write_text("{}", encoding="utf-8")
            fake_bin = root / "bin"
            fake_bin.mkdir()
            (fake_bin / "patch").write_text(
                "#!/bin/sh\nexit 0\n", encoding="utf-8"
            )
            (fake_bin / "patch").chmod(0o755)
            # Only test up to the openstick-tweaks dependency step by letting
            # later patch assertions see dummy markers.
            (root / "target/linux/msm89xx/image/msm8916.mk").write_text(
                "openstick-jz07uv10\n", encoding="utf-8"
            )
            (root / "package/network/config/wifi-scripts/files/lib/wifi").mkdir(
                parents=True
            )
            (
                root / "package/network/config/wifi-scripts/files/lib/wifi/mac80211.uc"
            ).write_text("JZ07U_V10\n", encoding="utf-8")
            (root / "target/linux/msm89xx/dts/msm8916-ufi-mf32.dts").write_text(
                "", encoding="utf-8"
            )
            (root / "target/linux/msm89xx/dts/msm8916-ufi-mf601.dts").write_text(
                'qcom,fast-charge-safe-voltage\ninterrupt-names = "usb_vbus";\n',
                encoding="utf-8",
            )
            (root / "target/linux/msm89xx/dts/msm8916.dtsi").write_text(
                "GCC_SDCC2_BCR\n", encoding="utf-8"
            )
            (root / "target/linux/msm89xx/config-6.12").write_text(
                "CONFIG_USB_CONFIGFS=y\n"
                "CONFIG_USB_CONFIGFS_RNDIS=y\n"
                "CONFIG_BATTERY_PM8916_BMS_VM=y\n"
                "CONFIG_CHARGER_PM8916_LBC=y\n",
                encoding="utf-8",
            )
            env = {
                "PATH": f"{fake_bin}:/usr/bin:/bin",
                "GITHUB_WORKSPACE": str(PROJECT_ROOT),
                "PROFILE": "jz07uv10",
                "JZ07UV10_RESCUE": "0",
            }
            res = subprocess.run(
                ["bash", str(PROJECT_ROOT / "diy-part2.sh")],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            patched_mk = (mk_dir / "Makefile").read_text(encoding="utf-8")
            self.assertNotIn("+rootfs-resizer", patched_mk)
            self.assertIn("+gc", patched_mk)
            self.assertIn("+android-tools-adbd", patched_mk)
            self.assertIn("+qmi-modem-410-init", patched_mk)
            self.assertIn("+PACKAGE_luci:luci-proto-modemmanager", patched_mk)


if __name__ == "__main__":
    unittest.main()
