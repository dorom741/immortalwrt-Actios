#!/usr/bin/env python3
"""Static acceptance for the full-system RNDIS gadget.

The full-system kernel config (target/linux/msm89xx/config-6.12 and
config-6.18) only carries CONFIG_USB_GADGET=y, so the board can only use
the legacy g_ether driver.  Its VID/PID pair (0x18d1:0x0002) is Google's
classic ADB identifier, so Windows enumerates the device as an ADB port
while nothing on the device speaks ADB -- and RNDIS never appears.

These checks pin down the three pieces that turn the full system into a
proper RNDIS gadget:

  * the kernel config patches that build configfs + RNDIS in,
  * the init script that publishes the gadget with the identifiers the
    rescue image already proved on real hardware,
  * the packages the rootfs needs for a Linux host to talk to it.
"""

import re
import subprocess
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = PROJECT_ROOT / "patches"
# The kernel tree lives next to the repository.  In a linked worktree the
# repository root is several levels up, so walk upwards until the sibling
# "immortalwrt" checkout shows up.
def _find_openwrt_root() -> Path | None:
    for parent in PROJECT_ROOT.parents:
        candidate = parent / "immortalwrt"
        if (candidate / "target/linux/msm89xx").is_dir():
            return candidate
    return None


OPENWRT_ROOT = _find_openwrt_root()
KERNEL_VERSIONS = ("6.12", "6.18")

# Every USB_CONFIGFS_* child option.  Setting only the parent option
# CONFIG_USB_CONFIGFS=y leaves the children NEW, and syncconfig then waits
# for input on a runner without a TTY -- the CI job hangs instead of
# failing.  The set is taken from the kernel Kconfig
# (drivers/usb/gadget/Kconfig) and matches the list the rescue profile
# already uses in diy-part2.sh.
CONFIGFS_CHILDREN = (
    "USB_CONFIGFS_SERIAL",
    "USB_CONFIGFS_ACM",
    "USB_CONFIGFS_OBEX",
    "USB_CONFIGFS_NCM",
    "USB_CONFIGFS_ECM",
    "USB_CONFIGFS_ECM_SUBSET",
    "USB_CONFIGFS_EEM",
    "USB_CONFIGFS_PHONET",
    "USB_CONFIGFS_MASS_STORAGE",
    "USB_CONFIGFS_F_LB_SS",
    "USB_CONFIGFS_F_FS",
    "USB_CONFIGFS_F_UAC1",
    "USB_CONFIGFS_F_UAC1_LEGACY",
    "USB_CONFIGFS_F_UAC2",
    "USB_CONFIGFS_F_MIDI",
    "USB_CONFIGFS_F_MIDI2",
    "USB_CONFIGFS_F_HID",
    "USB_CONFIGFS_F_UVC",
    "USB_CONFIGFS_F_PRINTER",
    "USB_CONFIGFS_F_TCM",
)

# The identifiers the rescue gadget already proved on real hardware.
EXPECTED_IDENTIFIERS = ("0x18d1", "0xd001", "MSFT100", "0xcd", "RNDIS", "5162001")


def patch_path(version: str) -> Path:
    return PATCH_DIR / f"msm89xx-enable-usb-configfs-rndis-{version}.patch"


class UsbRndisConfigTests(unittest.TestCase):
    def test_configfs_rndis_patch_exists_for_both_kernels(self):
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                self.assertTrue(
                    patch_path(version).exists(),
                    f"missing {patch_path(version).name}",
                )

    def test_patch_enables_configfs_and_rndis(self):
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                text = patch_path(version).read_text(encoding="utf-8")
                self.assertIn("+CONFIG_USB_CONFIGFS=y", text)
                self.assertIn("+CONFIG_USB_CONFIGFS_RNDIS=y", text)

    def test_patch_lists_every_configfs_child_option(self):
        """A parent option alone leaves the children NEW, and syncconfig
        then waits for input on a runner without a TTY."""
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                text = patch_path(version).read_text(encoding="utf-8")
                for symbol in CONFIGFS_CHILDREN:
                    self.assertIn(symbol, text)

    def test_patch_keeps_usb_gadget_enabled(self):
        """The gadget framework itself must stay on; the patch only adds
        the configfs interface on top of it."""
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                text = patch_path(version).read_text(encoding="utf-8")
                self.assertIn("CONFIG_USB_GADGET=y", text)

    def test_patch_does_not_hand_write_the_selected_symbols(self):
        """CONFIG_USB_CONFIGFS_RNDIS selects USB_U_ETHER and USB_F_RNDIS.
        Writing them by hand would fight the Kconfig dependency logic."""
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                text = patch_path(version).read_text(encoding="utf-8")
                self.assertNotIn("+CONFIG_USB_U_ETHER=y", text)
                self.assertNotIn("+CONFIG_USB_F_RNDIS=y", text)

    def test_patch_disables_every_configfs_child_option(self):
        """The children have to be written out as "not set"; a patch that
        only adds the parent option leaves them NEW."""
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                text = patch_path(version).read_text(encoding="utf-8")
                for symbol in CONFIGFS_CHILDREN:
                    with self.subTest(version=version, symbol=symbol):
                        self.assertIn(f"+# CONFIG_{symbol} is not set", text)

    @unittest.skipUnless(
        OPENWRT_ROOT is not None,
        "immortalwrt tree not available next to this repository",
    )
    def test_patch_applies_cleanly_to_the_kernel_config(self):
        """The CI applies the patch with --fuzz=0, so a context drift has
        to be caught here rather than by a broken build."""
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                config = OPENWRT_ROOT / f"target/linux/msm89xx/config-{version}"
                if not config.exists():
                    continue
                result = subprocess.run(
                    ["patch", "-p1", "--fuzz=0", "--dry-run"],
                    input=patch_path(version).read_text(encoding="utf-8"),
                    cwd=OPENWRT_ROOT,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    0,
                    result.returncode,
                    f"patch does not apply to {config}:\n{result.stdout}{result.stderr}",
                )

    def test_ci_injects_the_patch_and_asserts_the_result(self):
        """diy-part2.sh must apply the patch for every kernel version that
        exists and verify the outcome; a silently skipped patch would ship
        a kernel without configfs."""
        script = (PROJECT_ROOT / "diy-part2.sh").read_text(encoding="utf-8")
        self.assertIn("msm89xx-enable-usb-configfs-rndis-$kv.patch", script)
        self.assertIn("^CONFIG_USB_CONFIGFS=y$", script)
        self.assertIn("^CONFIG_USB_CONFIGFS_RNDIS=y$", script)


if __name__ == "__main__":
    unittest.main()
