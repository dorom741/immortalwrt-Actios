#!/usr/bin/env python3
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = PROJECT_ROOT / ".github/workflows/Build_高通410 imm.yml"
DIY_PART2_PATH = PROJECT_ROOT / "diy-part2.sh"


def workflow_step(text: str, name: str) -> str:
    marker = f"    - name: {name}\n"
    start = text.index(marker)
    end = text.find("\n    - name:", start + len(marker))
    return text[start:] if end == -1 else text[start:end]


class RescueWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
        cls.diy_part2 = DIY_PART2_PATH.read_text(encoding="utf-8")

    def test_rescue_profile_skips_all_feed_install_steps(self):
        rescue_condition = (
            "if: ${{ github.event.inputs.profile != 'jz07uv10-rescue' }}"
        )
        for step_name in (
            "Load custom feeds",
            "Update feeds",
            "Remove conflicting packages from smpackage",
            "Install feeds",
        ):
            with self.subTest(step=step_name):
                step = workflow_step(self.workflow, step_name)
                self.assertIn(rescue_condition, step)

    def test_rescue_config_rejects_installed_feed_packages(self):
        step = workflow_step(self.workflow, "Config defconfig")

        self.assertIn(
            "if [ -e package/feeds ] || [ -L package/feeds ]; then",
            step,
        )
        self.assertIn(
            "rescue build must not contain installed feed packages",
            step,
        )

    def test_rescue_profile_skips_custom_feed_packages(self):
        guard = 'if [ "${JZ07UV10_RESCUE:-0}" != "1" ]; then'
        theme = "git clone --depth=1 --branch luci-theme-liquid-v1.0-r22"
        firmware = "mkdir -p package/firmware/qcom-firmware-jz07uv10"

        guard_start = self.diy_part2.index(guard)
        theme_start = self.diy_part2.index(theme)
        firmware_start = self.diy_part2.index(firmware)
        guard_end = self.diy_part2.index("\nfi\n", firmware_start)

        self.assertLess(guard_start, theme_start)
        self.assertLess(theme_start, firmware_start)
        self.assertLess(firmware_start, guard_end)


if __name__ == "__main__":
    unittest.main()
