#!/usr/bin/env python3
"""Acceptance for the network defaults of the JZ07U_V10 full system.

Two things have to hold on the board:

  * br-lan lives in 192.168.41.0/24 instead of the upstream default
    192.168.1.0/24, so the USB link does not collide with the 192.168.1.x
    addressing a Windows host commonly uses on its own network,
  * the DHCP server hands out no default route and no DNS server, so a
    host that attaches over USB keeps its own gateway and resolver.

The defaults run as a uci-defaults script, so the file name decides
when it runs: "openstick_tweak" bridges usb0 into br-lan and sorts
before "zz-", which is why the script is named the way it is.
"""

import subprocess
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "files/etc/uci-defaults/zz-jz07uv10-net"


class NetDefaultsTests(unittest.TestCase):
    """The uci-defaults script that renumbers br-lan and quiets DHCP."""

    @classmethod
    def setUpClass(cls):
        if not SCRIPT.exists():
            return
        cls.text = SCRIPT.read_text(encoding="utf-8")

    def setUp(self):
        if not SCRIPT.exists():
            self.fail(f"missing {SCRIPT}")

    def test_defaults_file_exists_and_ordered_last(self):
        # uci-defaults scripts run in file name order, so the script has
        # to sort after "openstick_tweak" -- that one bridges usb0 into
        # br-lan, and a script that ran earlier would be undone by the
        # network restart it triggers.
        self.assertTrue(SCRIPT.name.startswith("zz-"))
        self.assertGreater(SCRIPT.name, "openstick_tweak")

    def test_lan_moved_to_192_168_41_1(self):
        self.assertIn("network.lan.ipaddr='192.168.41.1/24'", self.text)

    def test_no_gateway_and_no_dns_over_dhcp(self):
        # Option 3 is the router (gateway) and option 6 the DNS server.
        # An empty value suppresses the option, which is how dnsmasq is
        # told not to advertise them.
        self.assertIn("add_list dhcp.lan.dhcp_option '3'", self.text)
        self.assertIn("add_list dhcp.lan.dhcp_option '6'", self.text)

    def test_script_is_valid_sh(self):
        result = subprocess.run(
            ["sh", "-n", str(SCRIPT)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_comment_documents_the_wifi_tradeoff(self):
        # The suppression applies to every client of br-lan, WiFi
        # clients included.  The script has to say so and point at the
        # one-line way to undo it.
        self.assertIn("WiFi", self.text)
        self.assertIn("dhcp_option", self.text)

    def test_script_restarts_the_network_so_the_address_takes_effect(self):
        # openstick_tweak restarts the network while the uci-defaults
        # scripts run, so the network is already up with the old address
        # by the time this script changes it.  Without a restart the
        # board would keep 192.168.1.1.
        # Only the commands count, not the examples in the comments.
        commands = [
            line.strip()
            for line in self.text.splitlines()
            if line.strip().startswith("/etc/init.d/")
        ]
        self.assertIn("/etc/init.d/network restart", commands)
        self.assertIn("/etc/init.d/dnsmasq restart", commands)
        # dnsmasq reads the DHCP options from its own configuration, so
        # it has to come up after the network it serves.
        self.assertLess(
            commands.index("/etc/init.d/network restart"),
            commands.index("/etc/init.d/dnsmasq restart"),
        )


if __name__ == "__main__":
    unittest.main()
