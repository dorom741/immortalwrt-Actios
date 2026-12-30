#!/usr/bin/env python3
"""Acceptance for the network configuration of the JZ07U_V10 full system.

Two things have to hold on the board:

  * br-lan lives in 192.168.41.0/24 instead of the upstream default
    192.168.1.0/24, so the USB link does not collide with the 192.168.1.x
    addressing a Windows host commonly uses on its own network,
  * the DHCP server hands out no default route and no DNS server, so a
    host that attaches over USB keeps its own gateway and resolver.

Both are static values, so they are baked into the image at build time
instead of being applied by a script on the board: the management
address is written into config_generate, the DHCP options into the
dnsmasq configuration template.  A runtime script would have to fight
the uci-defaults ordering (openstick_tweak bridges usb0 into br-lan
and restarts the network) and would only take effect after a restart.
"""

import subprocess
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DIY = PROJECT_ROOT / "diy-part2.sh"
RUNTIME_SCRIPT = PROJECT_ROOT / "files/etc/uci-defaults/zz-jz07uv10-net"


class NetDefaultsTests(unittest.TestCase):
    """The build time network configuration of the jz07uv10 profile."""

    @classmethod
    def setUpClass(cls):
        if not DIY.exists():
            return
        cls.diy = DIY.read_text(encoding="utf-8")

    def setUp(self):
        if not DIY.exists():
            self.fail(f"missing {DIY}")

    def test_diy_part2_sets_the_management_address(self):
        self.assertIn("192.168.41.1", self.diy)
        self.assertIn("package/base-files/files/bin/config_generate", self.diy)

    def test_diy_part2_suppresses_gateway_and_dns(self):
        self.assertIn("dhcp.conf", self.diy)
        self.assertIn("dhcp_option '3'", self.diy)
        self.assertIn("dhcp_option '6'", self.diy)

    def test_diy_part2_verifies_every_sed(self):
        """A sed that does not match must not pass silently: the build
        would succeed and ship an image with the wrong address."""
        self.assertIn("grep -q", self.diy)

    def test_the_sed_only_runs_for_the_full_system(self):
        """diy-part2.sh runs for every profile, so the network change has
        to sit inside the jz07uv10 branch -- otherwise the images for
        the other boards would get this board's address."""
        sed_at = self.diy.index("192.168.41.1")
        rescue_at = self.diy.index("JZ07UV10_RESCUE:-0")
        self.assertLess(rescue_at, sed_at)

    def test_the_runtime_defaults_script_is_gone(self):
        """The build time configuration replaced the runtime script; a
        leftover copy would apply the same values a second time."""
        self.assertFalse(RUNTIME_SCRIPT.exists())

    def test_the_dhcp_sed_matches_the_template(self):
        """The sed has to match the template of the locked upstream tree.
        The section is written "config dhcp lan" without quotes there;
        a sed that expects quotes matches nothing and the build would
        ship an image that still hands out a default route."""
        self.assertIn("config dhcp lan", self.diy)
        self.assertNotIn("config dhcp 'lan'", self.diy)

    def test_diy_part2_is_valid_sh(self):
        result = subprocess.run(
            ["bash", "-n", str(DIY)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
