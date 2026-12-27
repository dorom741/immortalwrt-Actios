#!/usr/bin/env python3
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PATCH_PATH = PROJECT_ROOT / "patches/jz07uv10-kernel-bootstage-probe-6.12.patch"


def file_diff(patch: str, path: str) -> str:
    marker = f"diff --git a/{path} b/{path}\n"
    start = patch.index(marker)
    end = patch.find("\ndiff --git ", start + len(marker))
    return patch[start:] if end == -1 else patch[start:end]


def workflow_step(text: str, name: str) -> str:
    marker = f"    - name: {name}\n"
    start = text.index(marker)
    end = text.find("\n    - name:", start + len(marker))
    return text[start:] if end == -1 else text[start:end]


class ProbePatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patch = PATCH_PATH.read_text(encoding="utf-8")

    def test_head_markers_construct_the_full_physical_address_after_saving_boot_args(self):
        head = file_diff(self.patch, "arch/arm64/kernel/head.S")

        self.assertEqual(
            head.count("+\tmovz\tx0, #0x8ef0, lsl #16")
            + head.count("+\tmov\tx0, #0x8ef00000"),
            2,
        )
        self.assertNotIn("+\tmov\tx0, #0x8ef\n", head)
        self.assertLess(
            head.index("bl\tpreserve_boot_args"),
            min(
                pos
                for pos in (
                    head.find("+\tmovz\tx0, #0x8ef0, lsl #16"),
                    head.find("+\tmov\tx0, #0x8ef00000"),
                )
                if pos >= 0
            ),
        )
        self.assertIn("+\tmov\tw1, #0x0001", head)
        self.assertIn("+\tmovk\tw1, #0xa100, lsl #16\t// w1 = 0xa1000001", head)
        self.assertIn("+\tmov\tw1, #0x0002", head)
        self.assertIn("+\tmovk\tw1, #0xa100, lsl #16\t// w1 = 0xa1000002", head)

    def test_early_fixmap_is_released_after_stage_four(self):
        setup = file_diff(self.patch, "arch/arm64/kernel/setup.c")

        self.assertRegex(
            setup,
            r"\+\tjz07uv10_stage_probe\(0xA1000004\);\n"
            r"\+\tif \(jz07uv10_stage_probe_ptr\) \{\n"
            r"\+\t\tearly_memunmap\(jz07uv10_stage_probe_ptr, SZ_4K\);\n"
            r"\+\t\tjz07uv10_stage_probe_ptr = NULL;\n\+\t\}",
        )

    def test_c_marker_writes_clean_the_cache_line_to_poc(self):
        setup = file_diff(self.patch, "arch/arm64/kernel/setup.c")

        self.assertIn("+\tdcache_clean_poc(", setup)
        self.assertIn("+\tdsb(sy);", setup)
        self.assertIn("+#include <asm/barrier.h>", setup)

    def test_stages_five_and_six_follow_the_mappings_they_require(self):
        setup = file_diff(self.patch, "arch/arm64/kernel/setup.c")
        main = file_diff(self.patch, "init/main.c")

        self.assertRegex(
            setup,
            r" \tpaging_init\(\);\n\+\tjz07uv10_stage_probe_paging_ready = true;\n"
            r"\+\tjz07uv10_stage_probe\(0xA1000005\);",
        )
        self.assertRegex(
            main,
            r" \tmm_core_init\(\);\n\+\tjz07uv10_stage_probe\(0xA1000006\);",
        )
        self.assertNotIn("diff --git a/mm/mm_init.c", self.patch)

    def test_late_stage_uses_a_helper_retained_after_free_initmem(self):
        setup = file_diff(self.patch, "arch/arm64/kernel/setup.c")
        main = file_diff(self.patch, "init/main.c")

        self.assertIn("+__ref void jz07uv10_stage_probe(u32 stage)", setup)
        self.assertIn("+\tjz07uv10_stage_probe(0xA1000008);", main)
        self.assertRegex(
            main,
            r"(?ms)^@@ -\d+,\d+ \+\d+,\d+ @@ static int __ref kernel_init\(void \*unused\).*?"
            r"^ \tdo_sysctl_args\(\);\n\+\tjz07uv10_stage_probe\(0xA1000008\);",
        )

    def test_probe_run_does_not_publish_releases_or_delete_run_history(self):
        workflow = (PROJECT_ROOT / ".github/workflows/Build_高通410 imm.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("JZ07UV10_PROBE: ${{ inputs.probe && '1' || '0' }}", workflow)
        self.assertIn("UPLOAD_RELEASE: ${{ (github.event_name != 'workflow_dispatch' || inputs.publish_release) && !inputs.probe && 'true' || 'false' }}", workflow)
        cleanup = workflow_step(workflow, "Delete old workflow runs via GitHub API")
        self.assertIn("env.UPLOAD_RELEASE == 'true'", cleanup)


if __name__ == "__main__":
    unittest.main()
