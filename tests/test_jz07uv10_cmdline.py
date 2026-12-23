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

DIFF_META = ("diff --git ", "index ", "--- ", "+++ ", "@@")


class CmdlineTest(unittest.TestCase):
    def setUp(self):
        text = PATCH.read_text(encoding="utf-8")
        # Leading `#` comment lines describe the change; only the diff is applied.
        self.diff = text[text.index("diff --git "):]

    def _applied_text(self):
        """What the patch leaves in the target file: added and context lines only."""
        lines = []
        for line in self.diff.splitlines():
            if line.startswith(DIFF_META) or line.startswith("-"):
                continue
            if line.startswith(("+", " ")):
                lines.append(line[1:])
        return "\n".join(lines)

    def _profile_block(self):
        match = re.search(
            r"define Device/openstick-jz07uv10\n(.*?)^endef$",
            self._applied_text(),
            re.DOTALL | re.MULTILINE,
        )
        self.assertIsNotNone(
            match, "no Device/openstick-jz07uv10 define block in the patch"
        )
        return match.group(1)

    def _cmdline(self):
        match = re.search(r'CMDLINE := "([^"]*)"', self._profile_block())
        self.assertIsNotNone(
            match, "no CMDLINE assignment in the openstick-jz07uv10 profile"
        )
        return match.group(1)

    def test_cmdline_is_exactly_as_expected(self):
        self.assertEqual(
            self._cmdline(),
            EXPECTED,
            "openstick-jz07uv10 CMDLINE differs from the expected command line",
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
