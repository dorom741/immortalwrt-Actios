#!/usr/bin/env python3
"""Root login shell must default to GNU Bash only on the full JZ07U_V10 profile.

SSH (Dropbear), serial login and locked adbd all read root's pw_shell field
from /etc/passwd. Switching only root's shell to /bin/bash gives interactive
sessions Bash while leaving /bin/sh as BusyBox ash for system scripts and
keeping the rescue initramfs and other profiles untouched.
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
CONFIG = PROJECT_ROOT / "config/jz07uv10.config"
WORKFLOW = PROJECT_ROOT / ".github/workflows/Build_高通410 imm.yml"
RESCUE_TOOL = PROJECT_ROOT / "tools/configure_jz07uv10_rescue.py"


class ShellAndUiDefaultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = CONFIG.read_text(encoding="utf-8")
        cls.workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_root_login_shell_is_bash_only_on_full_profile(self):
        self.assertIn("CONFIG_PACKAGE_bash=y", self.config)
        self.assertNotIn("# CONFIG_PACKAGE_bash is not set", self.config)

        # Full JZ07 profile rewrites only root's login shell to /bin/bash.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            res = run_diy(root, profile="jz07uv10", rescue="0")
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = (root / "package/base-files/files/etc/passwd").read_text(
                encoding="utf-8"
            ).splitlines()
            self.assertEqual(lines[0], "root:x:0:0:root:/root:/bin/bash")
            self.assertEqual(lines[1], "daemon:*:1:1:daemon:/var:/bin/false")
            self.assertEqual(lines[2], "network:*:101:101:network:/var:/bin/false")
            self.assertEqual(lines[3], "nobody:*:65534:65534:nobody:/var:/bin/false")

        # Rescue profile leaves root's login shell as /bin/ash.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            (root / ".config").write_text(
                "CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-jz07uv10=y\n",
                encoding="utf-8",
            )
            res = run_diy(root, profile="jz07uv10-rescue", rescue="1")
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = (root / "package/base-files/files/etc/passwd").read_text(
                encoding="utf-8"
            ).splitlines()
            self.assertEqual(lines[0], "root:x:0:0:root:/root:/bin/ash")

        # Other profiles leave root's login shell as /bin/ash.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            res = run_diy(root, profile="ufi003", rescue="0")
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = (root / "package/base-files/files/etc/passwd").read_text(
                encoding="utf-8"
            ).splitlines()
            self.assertEqual(lines[0], "root:x:0:0:root:/root:/bin/ash")

        # Rescue package pruner strips bash out of .config.
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / ".config"
            cfg.write_text(
                "CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-jz07uv10=y\n"
                "CONFIG_PACKAGE_base-files=y\n"
                "CONFIG_PACKAGE_bash=y\n",
                encoding="utf-8",
            )
            res = subprocess.run(
                ["python3", str(RESCUE_TOOL), "prune", "--config", str(cfg)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("# CONFIG_PACKAGE_bash is not set", cfg.read_text("utf-8"))

        # CI verifies bash binary, /etc/shells, /etc/passwd and /bin/sh on full JZ07,
        # and verifies root stays /bin/ash on rescue.
        self.assertIn("/bin/bash", self.workflow)
        self.assertIn("/etc/shells", self.workflow)
        self.assertIn("root:.*:/bin/bash", self.workflow)
        self.assertIn("root:.*:/bin/ash", self.workflow)

    def test_jz07_full_ui_uses_argon_and_moves_guide(self):
        self.assertIn("CONFIG_PACKAGE_luci-theme-argon=y", self.config)
        self.assertIn("# CONFIG_PACKAGE_luci-theme-liquid is not set", self.config)
        self.assertNotIn("CONFIG_PACKAGE_luci-theme-liquid=y", self.config)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            res = run_diy(root, profile="jz07uv10", rescue="0")
            self.assertEqual(res.returncode, 0, res.stderr)
            git_log = (root / "git.log").read_text("utf-8") if (root / "git.log").exists() else ""
            self.assertNotIn("luci-theme-liquid", git_log)
            self.assertFalse(
                (root / "files/etc/uci-defaults/40_luci-theme-liquid-default").exists()
            )
            argon_default = root / "files/etc/uci-defaults/40_luci-theme-argon-default"
            self.assertTrue(argon_default.exists())
            text = argon_default.read_text("utf-8")
            self.assertIn("/luci-static/argon", text)
            self.assertIn("/luci-static/liquid", text)
            self.assertFalse((root / "files/www/index.html").exists())
            self.assertEqual((root / "files/www/guide.html").read_text("utf-8"), "guide")
            self.assertEqual((root / "files/www/content.json").read_text("utf-8"), "{}")

        # Other profiles keep Liquid and the original index.html guide.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            res = run_diy(root, profile="ufi003", rescue="0")
            self.assertEqual(res.returncode, 0, res.stderr)
            git_log = (root / "git.log").read_text("utf-8") if (root / "git.log").exists() else ""
            self.assertIn("luci-theme-liquid", git_log)
            self.assertTrue(
                (root / "files/etc/uci-defaults/40_luci-theme-liquid-default").exists()
            )
            self.assertTrue((root / "files/www/index.html").exists())


if __name__ == "__main__":
    unittest.main()
