#!/usr/bin/env python3
"""ADB must announce the Microsoft OS descriptors so Windows binds it itself.

The stock adbd of this image talks functionfs with the version 1 descriptor
format, which has no room for the MS OS descriptors at all.  Windows then
has no idea which driver the ADB interface wants, and the user has to
install one by hand -- and with that driver on the composite device rather
than on its interface, Windows does not even split the device into
interfaces, so adb.exe, which enumerates interfaces by GUID, finds nothing.

The version 2 format carries the MS OS descriptors: an extended
compatibility id naming WinUSB and an extended property naming the
interface GUID that adb.exe enumerates by.  With those in place Windows
asks the device what to load and the driver install becomes unnecessary.

The patch is applied to a fork of the upstream sources, so a context drift
there has to fail the build loudly instead of silently producing an image
whose adbd lacks the descriptors.
"""

import re
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PATCH = PROJECT_ROOT / "patches/android-tools-adbd-ms-os-desc.patch"
DIY_PART2 = PROJECT_ROOT / "diy-part2.sh"
WORKFLOW = PROJECT_ROOT / ".github/workflows/Build_高通410 imm.yml"

# The GUID adb.exe enumerates interfaces by.  It is the same one the
# upstream android_winusb.inf registers.
ADB_INTERFACE_GUID = "F72FE0D4-CBCB-407d-8814-9ED673D0DD6B"


class AdbModTests(unittest.TestCase):
    """The adbd patch and the way the build injects and verifies it."""

    @classmethod
    def setUpClass(cls):
        cls.patch = PATCH.read_text(encoding="utf-8") if PATCH.exists() else ""
        cls.diy = DIY_PART2.read_text(encoding="utf-8") if DIY_PART2.exists() else ""
        cls.workflow = (
            WORKFLOW.read_text(encoding="utf-8") if WORKFLOW.exists() else ""
        )

    def test_the_patch_exists(self):
        self.assertTrue(PATCH.exists(), f"missing {PATCH}")

    def test_the_patch_targets_the_adbd_usb_source(self):
        self.assertIn("core/adbd/usb_linux_client.c", self.patch)

    def test_the_patch_switches_to_the_version_2_format(self):
        """Version 1 has no field for the MS OS descriptors, so they
        cannot simply be added to it."""
        self.assertIn("FUNCTIONFS_DESCRIPTORS_MAGIC_V2", self.patch)

    def test_the_patch_asks_for_the_ms_os_descriptors(self):
        self.assertIn("FUNCTIONFS_HAS_MS_OS_DESC", self.patch)

    def test_the_patch_counts_the_two_os_descriptors(self):
        """One header for the extended compatibility id and one for the
        extended property; the kernel reads exactly that many."""
        self.assertRegex(self.patch, r"\.os_count\s*=\s*2")

    def test_the_patch_names_the_driver_windows_should_load(self):
        """WinUSB is the driver adb.exe talks to; the extended
        compatibility id spells it out in the first eight bytes."""
        self.assertRegex(self.patch, r"CompatibleID\s*=\s*\{'W',\s*'I',\s*'N'")

    def test_the_patch_names_the_interface_guid_adb_enumerates_by(self):
        self.assertIn(ADB_INTERFACE_GUID, self.patch)
        self.assertIn("DeviceInterfaceGUID", self.patch)

    def test_the_patch_does_not_change_the_interface_class(self):
        """The ADB interface must keep its class, subclass and protocol
        or Windows will not recognise it as ADB at all.  The patch adds
        the OS descriptors and leaves the interface alone, so the class
        must not show up among the lines it rewrites."""
        rewritten = [
            line
            for line in self.patch.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ]
        for symbol in ("ADB_CLASS", "ADB_SUBCLASS", "ADB_PROTOCOL"):
            for line in rewritten:
                self.assertNotIn(
                    symbol, line, f"the patch rewrites {symbol}"
                )

    def test_the_patch_keeps_the_string_descriptor(self):
        """The interface name is what the host shows; dropping it would
        make the device show up without a name."""
        self.assertIn("ADB Interface", self.patch)

    def test_the_build_installs_the_patch_into_the_package(self):
        """OpenWrt applies the patches of a package automatically, so the
        patch only has to be in place before the package is built."""
        self.assertIn("android-tools-adbd-ms-os-desc.patch", self.diy)
        self.assertRegex(self.diy, r"package/feeds/\S*android-tools")

    def test_the_build_fails_when_the_package_is_missing(self):
        """Without the package there is no adbd at all, and the image
        would quietly ship without ADB."""
        self.assertRegex(self.diy, r"错误：找不到 adbd 包目录")

    def test_the_build_checks_the_built_adbd(self):
        """The patch is applied while the package is built, long after
        the injection, so the built binary has to be checked."""
        self.assertIn("Verify the built adbd carries the MS OS descriptors",
                      self.workflow)
        self.assertIn(ADB_INTERFACE_GUID, self.workflow)

    def test_the_workflow_stays_valid_yaml(self):
        import yaml

        data = yaml.safe_load(self.workflow)
        self.assertIn("jobs", data)


if __name__ == "__main__":
    unittest.main()
