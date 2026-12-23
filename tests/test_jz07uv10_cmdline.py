#!/usr/bin/env python3
"""Check the JZ07U_V10 kernel command line in the device profile patch."""

import re
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
PATCH = REPO / "patches/msm89xx-add-jz07uv10-device.patch"

EXPECTED = (
    "earlycon=msm_serial_dm,0x078b0000 console=ttyMSM0,115200 "
    "root=/dev/mmcblk0p23 rw rootwait"
)


class CmdlineTest(unittest.TestCase):
    def setUp(self):
        self.text = PATCH.read_text(encoding="utf-8")

    def _profile_block(self):
        match = re.search(
            r"define Device/openstick-jz07uv10\n(.*?)endef",
            self.text,
            re.DOTALL,
        )
        self.assertIsNotNone(
            match, "no Device/openstick-jz07uv10 define block found in the patch"
        )
        return match.group(1)

    def _cmdline(self):
        match = re.search(r'CMDLINE := "([^"]*)"', self._profile_block())
        self.assertIsNotNone(
            match, "no CMDLINE assignment found in the openstick-jz07uv10 profile"
        )
        return match.group(1)

    def test_cmdline_is_present(self):
        self.assertIn(
            f'CMDLINE := "{EXPECTED}"',
            self._profile_block(),
            "openstick-jz07uv10 profile does not set the expected CMDLINE",
        )

    def test_cmdline_does_not_request_tty0(self):
        self.assertNotIn(
            "console=tty0",
            self._cmdline(),
            "cmdline still requests console=tty0, which cannot register without a display",
        )

    def test_cmdline_names_the_earlycon_driver_and_address(self):
        self.assertIn(
            "earlycon=msm_serial_dm,0x078b0000",
            self._cmdline(),
            "cmdline does not name the earlycon driver and UART2 address explicitly",
        )

    def test_cmdline_keeps_p23_root(self):
        self.assertIn(
            "root=/dev/mmcblk0p23",
            self._cmdline(),
            "cmdline must keep root=/dev/mmcblk0p23",
        )


if __name__ == "__main__":
    unittest.main()
