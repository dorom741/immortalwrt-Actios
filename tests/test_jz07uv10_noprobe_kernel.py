#!/usr/bin/env python3
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = PROJECT_ROOT / ".github/workflows/Build_高通410 imm.yml"
DIY_PART2_PATH = PROJECT_ROOT / "diy-part2.sh"


class NoProbeKernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
        cls.diy_part2 = DIY_PART2_PATH.read_text(encoding="utf-8")

    def test_probe_patch_remains_explicitly_opt_in(self):
        self.assertIn('if [ "${JZ07UV10_PROBE:-0}" = "1" ]; then', self.diy_part2)
        self.assertIn("jz07uv10-kernel-bootstage-probe-6.12.patch", self.diy_part2)
        self.assertIn("JZ07UV10_PROBE: ${{ inputs.probe && '1' || '0' }}", self.workflow)

    def test_manual_diagnostic_build_can_disable_release_and_cleanup(self):
        self.assertIn("publish_release:", self.workflow)
        self.assertIn("default: true", self.workflow)
        self.assertIn(
            "UPLOAD_RELEASE: ${{ (github.event_name != 'workflow_dispatch' || inputs.publish_release) && !inputs.probe && 'true' || 'false' }}",
            self.workflow,
        )

        cleanup = self.workflow[
            self.workflow.index("    - name: Delete old workflow runs via GitHub API"):
        ]
        self.assertIn("if: ${{ always() && env.UPLOAD_RELEASE == 'true' }}", cleanup)


if __name__ == "__main__":
    unittest.main()
