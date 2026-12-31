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

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DIY = PROJECT_ROOT / "diy-part2.sh"
WORKFLOW = PROJECT_ROOT / ".github/workflows/Build_高通410 imm.yml"
RUNTIME_SCRIPT = PROJECT_ROOT / "files/etc/uci-defaults/zz-jz07uv10-net"


def seed_openwrt_tree(root: Path, profile_mk_marker: str = "openstick-jz07uv10") -> None:
    """Create a minimal OpenWrt staging tree matching the locked upstream layout."""
    (root / "package/base-files/files/bin").mkdir(parents=True)
    (root / "package/base-files/files/bin/config_generate").write_text(
        "\t\t\tcase \"$1\" in\n"
        "\t\t\t\tlan) ipad=${ipaddr:-\"192.168.1.1\"} ;;\n"
        "\t\t\t\t*) ipad=${ipaddr:-\"192.168.$((addr_offset++)).1\"} ;;\n"
        "\t\t\tesac\n",
        encoding="utf-8",
    )
    (root / "package/base-files/files/etc").mkdir(parents=True)
    (root / "package/base-files/files/etc/passwd").write_text(
        "root:x:0:0:root:/root:/bin/ash\n"
        "daemon:*:1:1:daemon:/var:/bin/false\n"
        "network:*:101:101:network:/var:/bin/false\n"
        "nobody:*:65534:65534:nobody:/var:/bin/false\n",
        encoding="utf-8",
    )
    (root / "package/network/services/dnsmasq/files").mkdir(parents=True)
    (root / "package/network/services/dnsmasq/files/dhcp.conf").write_text(
        "config dnsmasq\n"
        "\toption domain\t'lan'\n\n"
        "config dhcp lan\n"
        "\toption interface\tlan\n"
        "\toption start \t100\n"
        "\toption limit\t150\n"
        "\toption leasetime\t12h\n\n"
        "config dhcp wan\n"
        "\toption interface\twan\n"
        "\toption ignore\t1\n",
        encoding="utf-8",
    )
    mk_dir = root / "package/feeds/openstick/openstick-tweaks"
    mk_dir.mkdir(parents=True)
    (mk_dir / "Makefile").write_text(
        "\tDEPENDS:=+gc +android-tools-adbd +rootfs-resizer +qmi-modem-410-init +PACKAGE_luci:luci-proto-modemmanager\n",
        encoding="utf-8",
    )
    (root / "package/feeds/openstick/android-tools").mkdir(parents=True)
    (root / "target/linux/msm89xx/dts").mkdir(parents=True)
    (root / "target/linux/msm89xx/dts/msm8916-ufi-mf32.dts").write_text("", encoding="utf-8")
    (root / "target/linux/msm89xx/dts/msm8916-ufi-mf601.dts").write_text(
        'qcom,fast-charge-safe-voltage\ninterrupt-names = "usb_vbus";\n',
        encoding="utf-8",
    )
    (root / "target/linux/msm89xx/dts/msm8916.dtsi").write_text(
        "GCC_SDCC2_BCR\n", encoding="utf-8"
    )
    (root / "target/linux/msm89xx/image").mkdir(parents=True)
    (root / "target/linux/msm89xx/image/msm8916.mk").write_text(
        f"{profile_mk_marker}\n", encoding="utf-8"
    )
    (root / "package/network/config/wifi-scripts/files/lib/wifi").mkdir(parents=True)
    (root / "package/network/config/wifi-scripts/files/lib/wifi/mac80211.uc").write_text(
        "JZ07U_V10\n", encoding="utf-8"
    )
    (root / "target/linux/msm89xx/config-6.12").write_text(
        "CONFIG_USB_CONFIGFS=y\n"
        "CONFIG_USB_CONFIGFS_RNDIS=y\n"
        "CONFIG_BATTERY_PM8916_BMS_VM=y\n"
        "CONFIG_CHARGER_PM8916_LBC=y\n",
        encoding="utf-8",
    )
    (root / "files/etc/uci-defaults").mkdir(parents=True)
    (root / "files/etc/uci-defaults/40_luci-theme-liquid-default").write_text(
        "#!/bin/sh\n", encoding="utf-8"
    )
    (root / "files/etc/init.d").mkdir(parents=True)
    (root / "files/etc/init.d/jz07uv10-time-floor").write_text(
        'TIME_FLOOR="__JZ07UV10_TIME_FLOOR__"\ndate -s @"$TIME_FLOOR"\n',
        encoding="utf-8",
    )
    (root / "files/www").mkdir(parents=True)
    (root / "files/www/index.html").write_text("guide", encoding="utf-8")
    (root / "files/www/content.json").write_text("{}", encoding="utf-8")
    fake_bin = root / "bin"
    fake_bin.mkdir()
    for tool, body in (
        ("patch", "#!/bin/sh\nexit 0\n"),
        ("git", "#!/bin/sh\nmkdir -p package/luci-theme-liquid\necho git \"$@\" >> \"$GIT_LOG\"\nexit 0\n"),
    ):
        p = fake_bin / tool
        p.write_text(body, encoding="utf-8")
        p.chmod(0o755)


def run_diy(root: Path, profile: str, rescue: str = "0", custom_ip: str = "") -> subprocess.CompletedProcess:
    git_log = root / "git.log"
    env = {
        "PATH": f"{root / 'bin'}:/usr/bin:/bin",
        "GITHUB_WORKSPACE": str(PROJECT_ROOT),
        "PROFILE": profile,
        "JZ07UV10_RESCUE": rescue,
        "CUSTOM_IP": custom_ip,
        "GIT_LOG": str(git_log),
    }
    return subprocess.run(
        ["bash", str(DIY)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )


def parse_dhcp_lan(dhcp_conf: str) -> str:
    match = re.search(r"(^config dhcp lan\n(?:(?!^config ).*\n?)*)", dhcp_conf, re.M)
    return match.group(1) if match else ""


class NetDefaultsTests(unittest.TestCase):
    """The build time network configuration of the jz07uv10 profile."""

    def test_explicit_management_address_may_share_the_upstream_prefix(self):
        for address in ("192.168.1.1", "192.168.1.10"):
            with self.subTest(address=address), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                seed_openwrt_tree(root)
                run = run_diy(root, "jz07uv10", custom_ip=address)
                self.assertEqual(run.returncode, 0, run.stderr)
                cfg = (root / "package/base-files/files/bin/config_generate").read_text()
                self.assertIn(f'lan) ipad=${{ipaddr:-"{address}"}} ;;', cfg)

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

    def test_generated_lan_defaults(self):
        # JZ07 without override gets 192.168.41.1 and exactly two list dhcp_option lines.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            res = run_diy(root, profile="jz07uv10", rescue="0", custom_ip="")
            self.assertEqual(res.returncode, 0, res.stderr)
            cfg = (root / "package/base-files/files/bin/config_generate").read_text("utf-8")
            self.assertIn('ipad=${ipaddr:-"192.168.41.1"}', cfg)
            self.assertNotIn("192.168.1.1", cfg)
            dhcp = (root / "package/network/services/dnsmasq/files/dhcp.conf").read_text("utf-8")
            lan = parse_dhcp_lan(dhcp)
            self.assertEqual(re.findall(r"^\s*list dhcp_option '[^']+'$", lan, re.M), [
                "\tlist dhcp_option '3'",
                "\tlist dhcp_option '6'",
            ])
            self.assertNotIn("option dhcp_option", dhcp)
            self.assertIn("config dhcp wan\n\toption interface\twan\n\toption ignore\t1", dhcp)

        # JZ07 with explicit __ip__ override applies the validated IP in one pass.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            res = run_diy(root, profile="jz07uv10", rescue="0", custom_ip="192.168.55.1")
            self.assertEqual(res.returncode, 0, res.stderr)
            cfg = (root / "package/base-files/files/bin/config_generate").read_text("utf-8")
            self.assertIn('ipad=${ipaddr:-"192.168.55.1"}', cfg)
            self.assertNotIn("192.168.1.1", cfg)
            self.assertNotIn("192.168.41.1", cfg)

        # JZ07 rejects invalid custom IP instead of corrupting config_generate.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            res = run_diy(root, profile="jz07uv10", rescue="0", custom_ip="999.1.1.1")
            self.assertNotEqual(res.returncode, 0)

        # Other profiles keep upstream 192.168.1.1 and unmodified dhcp.conf.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seed_openwrt_tree(root)
            res = run_diy(root, profile="ufi003", rescue="0", custom_ip="")
            self.assertEqual(res.returncode, 0, res.stderr)
            cfg = (root / "package/base-files/files/bin/config_generate").read_text("utf-8")
            self.assertIn('ipad=${ipaddr:-"192.168.1.1"}', cfg)
            self.assertNotIn("192.168.41.1", cfg)
            dhcp = (root / "package/network/services/dnsmasq/files/dhcp.conf").read_text("utf-8")
            self.assertNotIn("dhcp_option", dhcp)

        # Workflow passes extra_packages as env (never raw interpolation into shell)
        # and uses the effective IP for release notes, without nesting openwrt/files.
        wf = WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("RAW='${{ inputs.extra_packages }}'", wf)
        self.assertIn("EFFECTIVE_IP", wf)
        self.assertNotIn("[ -e files ] && mv files openwrt/files", wf)


if __name__ == "__main__":
    unittest.main()
