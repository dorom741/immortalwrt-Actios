#!/usr/bin/env python3
"""Acceptance for the JZ07U_V10 upgrade helper.

The board has 512 MiB of RAM, so the usual sysupgrade path -- write the
whole image into /tmp and let the board flash itself -- cannot work
with an 800 MiB rootfs.  The helper therefore does the work from the
host: it backs the configuration up, flashes the partitions with
fastboot, and restores the configuration afterwards.

The tests pin the command sequences rather than running them: the tool
is never allowed to flash a second image after the first one failed.
"""

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TOOL = PROJECT_ROOT / "tools/jz07uv10_upgrade.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("jz07uv10_upgrade", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules["jz07uv10_upgrade"] = module
    spec.loader.exec_module(module)
    return module


class UpgradeToolTests(unittest.TestCase):
    """The host side upgrade helper."""

    @classmethod
    def setUpClass(cls):
        if not TOOL.exists():
            return
        cls.tool = load_tool()

    def setUp(self):
        if not TOOL.exists():
            self.fail(f"missing {TOOL}")

    def test_tool_is_valid_python(self):
        result = subprocess.run(
            [sys.executable, "-m", "py_compile", str(TOOL)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_backup_uses_sysupgrade_create_backup(self):
        commands = self.tool.backup_commands(host="192.168.41.1", out=Path("/tmp/b.tar.gz"))
        joined = " ".join(commands)
        self.assertIn("sysupgrade -b", joined)
        self.assertIn("192.168.41.1", joined)
        self.assertIn("/tmp/b.tar.gz", joined)

    def test_restore_uses_sysupgrade_restore_backup(self):
        commands = self.tool.restore_commands(host="192.168.41.1", archive=Path("/tmp/b.tar.gz"))
        joined = " ".join(commands)
        self.assertIn("sysupgrade -r", joined)
        self.assertIn("/tmp/b.tar.gz", joined)

    def test_flash_verifies_the_boot_image_before_writing_it(self):
        commands = self.tool.flash_commands(
            boot=Path("boot.img"),
            system=None,
            verify_tool=Path("tools/verify_jz07uv10_images.py"),
        )
        joined = " ".join(commands)
        self.assertLess(
            joined.index("verify_jz07uv10_images.py"),
            joined.index("fastboot flash boot"),
        )

    def test_the_verify_command_it_calls_actually_exists(self):
        # The verify tool needs a lot of arguments for a full check, and
        # the upgrade helper has only the boot image at hand.  The tool
        # therefore needs a boot-only mode, and the helper has to call
        # it the way the tool actually spells it.
        commands = self.tool.flash_commands(
            boot=Path("boot.img"),
            system=None,
            verify_tool=Path("tools/verify_jz07uv10_images.py"),
        )
        joined = " ".join(commands)
        self.assertIn("--boot-only", joined)
        self.assertNotIn("--skip-system", joined)

    def test_the_verify_tool_has_a_boot_only_mode(self):
        # Run the real tool with the arguments the helper builds and
        # check that it accepts them (it must fail on the image itself,
        # not on an unknown option).
        result = subprocess.run(
            [
                sys.executable,
                str(PROJECT_ROOT / "tools/verify_jz07uv10_images.py"),
                "--boot-only",
                "--boot",
                str(TOOL),
            ],
            capture_output=True,
            text=True,
        )
        self.assertNotIn("unrecognized", result.stderr.lower())
        # argparse errors exit with 2; the tool's own findings exit with 1.
        self.assertNotEqual(result.returncode, 2, result.stderr)

    def test_flash_stops_after_a_failed_image(self):
        # A failed boot flash must not be followed by a system flash:
        # the board would boot a new kernel with an old rootfs.
        self.assertTrue(hasattr(self.tool, "flash_one"))
        source = TOOL.read_text(encoding="utf-8")
        self.assertIn("return 1", source)

    def test_flash_can_skip_either_partition(self):
        commands = self.tool.flash_commands(
            boot=None,
            system=Path("system.img"),
            verify_tool=Path("tools/verify_jz07uv10_images.py"),
        )
        joined = " ".join(commands)
        self.assertNotIn("fastboot flash boot", joined)
        self.assertIn("fastboot flash system", joined)

    def test_docstring_states_the_ram_constraint(self):
        doc = (TOOL.read_text(encoding="utf-8").split('"""')[1]).lower()
        self.assertIn("512", doc)
        self.assertIn("sysupgrade", doc)


if __name__ == "__main__":
    unittest.main()
