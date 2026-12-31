#!/usr/bin/env python3
"""Acceptance for the boot time floor of the JZ07U_V10 full system.

The board has no battery-backed RTC: every power-up starts the clock near
1970.  TLS certificates are then "not yet valid" and `opkg update` fails
with "SSL verify error: certificate is not yet valid" / "wget returned 5"
even though the feed mirror is reachable.

The sysntpd client (busybox ntpd, config_generate enables it by default)
fixes the clock as soon as an upstream route exists, but only after boot;
the floor closes the gap: the build stamps its own epoch into an early
init script (START=05) that raises the clock to at least the build time.
The floor is always in the past once the image ships, and NTP converges to
the real time afterwards.  Only the full jz07uv10 profile ships the
script; the rescue initramfs and the other boards keep their upstream
rootfs.
"""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_jz07uv10_net_defaults import run_diy, seed_openwrt_tree

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DIY = PROJECT_ROOT / "diy-part2.sh"
INIT_SCRIPT = PROJECT_ROOT / "files/etc/init.d/jz07uv10-time-floor"
PLACEHOLDER = "__JZ07UV10_TIME_FLOOR__"


class TimeFloorTests(unittest.TestCase):
    """The shipped init script and the way the build bakes the epoch."""

    @classmethod
    def setUpClass(cls):
        cls.diy = DIY.read_text(encoding="utf-8")
        cls.init = (
            INIT_SCRIPT.read_text(encoding="utf-8") if INIT_SCRIPT.exists() else ""
        )

    def test_init_script_ships_with_placeholder_and_logic(self):
        self.assertTrue(INIT_SCRIPT.exists(), f"missing {INIT_SCRIPT}")
        self.assertIn("START=05", self.init)
        # The placeholder is replaced with the build epoch at build time.
        self.assertIn(PLACEHOLDER, self.init)
        # The floor is applied with busybox date and never with a fixed year.
        self.assertIn("date -s @", self.init)
        # The script must survive the rescue profile and a missing stamp.
        self.assertIn("return 0", self.init)

    def test_init_script_is_valid_sh(self):
        result = subprocess.run(
            ["sh", "-n", str(INIT_SCRIPT)], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_boot_raises_a_stale_clock_without_rewinding_a_valid_clock(self):
        floor = 1798675200
        script = self.init.replace(PLACEHOLDER, str(floor))
        for now, expected in ((726, f"-s @{floor}\n"), (floor, ""), (floor + 3600, "")):
            with self.subTest(now=now):
                result = subprocess.run(
                    ["sh", "-c", '''
date() {
    if [ "$1" = +%s ]; then printf '%s\\n' "$NOW"; else printf '%s\\n' "$*"; fi
}
''' + script + "\nstart\n"],
                    env={"NOW": str(now)}, capture_output=True, text=True, check=True,
                )
                self.assertEqual(result.stdout, expected)

    def test_diy_bakes_the_epoch_only_for_the_full_profile(self):
        # Full system: the placeholder is replaced with the build epoch.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            res = run_diy(root, profile="jz07uv10", rescue="0")
            self.assertEqual(res.returncode, 0, res.stderr)
            baked = (
                root / "files/etc/init.d/jz07uv10-time-floor"
            ).read_text(encoding="utf-8")
            self.assertNotIn(PLACEHOLDER, baked)
            self.assertRegex(baked, r'TIME_FLOOR="\d+"')

        # Rescue profile: the script is removed from the staged overlay.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            (root / ".config").write_text(
                "CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-jz07uv10=y\n",
                encoding="utf-8",
            )
            res = run_diy(root, profile="jz07uv10-rescue", rescue="1")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(
                (root / "files/etc/init.d/jz07uv10-time-floor").exists()
            )

        # Other profiles: removed as well.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            res = run_diy(root, profile="ufi003", rescue="0")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(
                (root / "files/etc/init.d/jz07uv10-time-floor").exists()
            )

    def test_diy_verifies_the_bake(self):
        """A sed that does not match must not pass silently: the image
        would ship with the placeholder and the floor would never apply."""
        self.assertIn(f'sed -i "s/{PLACEHOLDER}/', self.diy)
        self.assertIn('grep -Fq \'date -s @"', self.diy)
        # The cleanup for the other profiles must run before the rescue
        # guard, so every non-full profile loses the script.
        block_at = self.diy.index("jz07uv10-time-floor")
        rescue_at = self.diy.index('if [ "${JZ07UV10_RESCUE:-0}" != "1" ]')
        self.assertLess(block_at, rescue_at)


if __name__ == "__main__":
    unittest.main()
