#!/usr/bin/env python3
"""Acceptance for JZ07U_V10 Wi-Fi package readiness and default AP generation.

Executes the actual locked upstream mac80211.uc generator (with the JZ07 patch
applied via `patch -p1 --fuzz=0`) through a minimal ucode-runtime shim on Node
so late PHY discovery, missing /dev/urandom, non-JZ07 boards, external PHYs
and existing UCI wireless configs are exercised against real generator code.
"""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PATCH = PROJECT_ROOT / "patches/msm89xx-jz07uv10-wifi-defaults.patch"
DIY = PROJECT_ROOT / "diy-part2.sh"
CONFIG = PROJECT_ROOT / "config/jz07uv10.config"
WORKFLOW = PROJECT_ROOT / ".github/workflows/Build_高通410 imm.yml"
VERIFY = PROJECT_ROOT / "tools/verify_jz07uv10_images.py"
LOCKED_UPSTREAM_REPO = PROJECT_ROOT.parents[2] / "immortalwrt"
LOCKED_COMMIT = (PROJECT_ROOT / "upstream_lock.txt").read_text("utf-8").strip()
MAC80211_REL = "package/network/config/wifi-scripts/files/lib/wifi/mac80211.uc"

WCNSS_PATH = (
    "platform/soc@0/a204000.remoteproc/remoteproc/remoteproc1/"
    "a204000.remoteproc:smd-edge:wcnss:wifi"
)
USB_PATH = "platform/soc@0/78d9000.usb/ci_hdrc.0/usb1/1-1/1-1:1.0"

UCODE_SHIM_JS = r"""
const fs = require("fs");
const path = require("path");

const fixture = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
let script = fs.readFileSync(process.argv[3], "utf8");

// Convert ucode-only syntax into equivalent JS while keeping generator logic intact.
script = script.replace(/^#!.*\n/, "");
script = script.replace(/^import .*;\n/gm, "");
script = script.replace(
  /for\s*\(\s*let\s+(\w+)\s*,\s*(\w+)\s+in\s+([^)]+)\)/g,
  "for (let [$1, $2] of Object.entries($3 || {}))"
);
script = script.replace(
  /for\s*\(\s*let\s+(\w+)\s+in\s+(\w+)\s*\)/g,
  "for (let $1 of $2)"
);

const stdout = [];
const stderr = [];
let exited = false;

const env = {
  readfile(p) {
    if (Object.prototype.hasOwnProperty.call(fixture.files, p)) {
      return fixture.files[p];
    }
    return null;
  },
  open(p, mode) {
    if (p === "/dev/urandom") {
      if (!fixture.urandomHex) return null;
      const buf = Buffer.from(fixture.urandomHex, "hex");
      return {
        read(n) { return buf.subarray(0, n); },
        close() {},
      };
    }
    return null;
  },
  hexenc(buf) {
    if (buf == null) return null;
    return Buffer.from(buf).toString("hex");
  },
  json(text) { return JSON.parse(text); },
  lc(s) { return String(s).toLowerCase(); },
  trim(s) { return String(s ?? "").trim(); },
  length(x) {
    if (x == null) return 0;
    if (typeof x === "string" || Array.isArray(x) || Buffer.isBuffer(x)) return x.length;
    return Object.keys(x).length;
  },
  substr(s, start, len) {
    s = String(s ?? "");
    const from = start < 0 ? Math.max(0, s.length + start) : start;
    return len === undefined ? s.slice(from) : s.slice(from, from + len);
  },
  match(s, re) { return String(s ?? "").match(re); },
  filter(arr, fn) { return arr.filter(fn); },
  index(arr, val) { return Array.isArray(arr) || typeof arr === "string" ? arr.indexOf(val) : -1; },
  split(s, sep) { return String(s ?? "").split(sep); },
  int(v) { return parseInt(v, 10); },
  print(s) { stdout.push(String(s)); },
  warn(s) { stderr.push(String(s)); },
  exit() { exited = true; throw "__UCODE_EXIT__"; },
  uci: {
    cursor() {
      return {
        get_all(section) { return fixture.uci[section] ?? null; },
      };
    },
  },
};

try {
  const fn = new Function(...Object.keys(env), script);
  fn(...Object.values(env));
} catch (err) {
  if (err !== "__UCODE_EXIT__") throw err;
}
process.stdout.write(JSON.stringify({ stdout: stdout.join(""), stderr: stderr.join("") }));
"""


def load_upstream_mac80211() -> str:
    res = subprocess.run(
        ["git", "-C", str(LOCKED_UPSTREAM_REPO), "show", f"{LOCKED_COMMIT}:{MAC80211_REL}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout


def parse_uci_batch(output: str) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("set wireless."):
            continue
        lhs, rhs = line[len("set wireless."):].split("=", 1)
        val = rhs.strip("'")
        if "." in lhs:
            sec, opt = lhs.split(".", 1)
            sections.setdefault(sec, {})[opt] = val
        else:
            sections.setdefault(lhs, {})[".type"] = val
    return sections


def make_phy(path: str) -> dict:
    return {
        "path": path,
        "info": {
            "bands": {
                "2G": {
                    "ht": True,
                    "max_width": 40,
                }
            },
            "radios": [],
        },
    }


class WifiDefaultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which("node")
        cls.upstream_script = load_upstream_mac80211()

    def _patched_script(self, tmp: Path) -> Path:
        self.assertTrue(PATCH.exists(), f"missing {PATCH}")
        target = tmp / MAC80211_REL
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.upstream_script, encoding="utf-8")
        res = subprocess.run(
            ["patch", "-p1", "--fuzz=0"],
            cwd=tmp,
            input=PATCH.read_text(encoding="utf-8"),
            text=True,
            capture_output=True,
        )
        self.assertEqual(res.returncode, 0, f"patch failed:\n{res.stdout}\n{res.stderr}")
        return target

    def _run_generator(self, script_path: Path, fixture: dict) -> tuple[str, str]:
        self.assertIsNotNone(self.node, "node runtime is required for mac80211.uc fixture tests")
        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp) / "shim.js"
            fx = Path(tmp) / "fixture.json"
            shim.write_text(UCODE_SHIM_JS, encoding="utf-8")
            fx.write_text(json.dumps(fixture), encoding="utf-8")
            res = subprocess.run(
                [self.node, str(shim), str(fx), str(script_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = json.loads(res.stdout)
            return payload["stdout"], payload["stderr"]

    def test_late_phy_gets_protected_ap(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = self._patched_script(Path(tmp))

            # 1) No PHY yet: must not fabricate radio0.
            empty_out, _ = self._run_generator(script, {
                "files": {
                    "/etc/board.json": json.dumps({"model": {"id": "thwc,jz07uv10"}}),
                    "/proc/device-tree/compatible": "thwc,jz07uv10\0qcom,msm8916\0",
                },
                "uci": {},
                "urandomHex": "0123456789abcdef01234567",
            })
            self.assertEqual(empty_out.strip(), "")

            # 2) Late onboard wcn36xx PHY gets protected 2.4 GHz lan AP.
            base_files = {
                "/etc/board.json": json.dumps({
                    "model": {"id": "thwc,jz07uv10"},
                    "wlan": {"phy0": make_phy(WCNSS_PATH)},
                }),
                "/proc/device-tree/compatible": "thwc,jz07uv10\0qcom,msm8916\0",
                "/sys/class/ieee80211/phy0/macaddress": "02:00:12:34:56:78\n",
                "/sys/class/ieee80211/phy0/device/uevent": "DRIVER=wcn36xx\n",
            }
            out1, _ = self._run_generator(script, {
                "files": base_files,
                "uci": {},
                "urandomHex": "0123456789abcdef01234567",
            })
            cfg1 = parse_uci_batch(out1)
            self.assertEqual(cfg1["radio0"]["band"], "2g")
            self.assertEqual(cfg1["default_radio0"]["network"], "lan")
            self.assertEqual(cfg1["default_radio0"]["mode"], "ap")
            self.assertEqual(cfg1["default_radio0"]["ssid"], "JZ07U_V10")
            self.assertEqual(cfg1["default_radio0"]["encryption"], "psk2")
            self.assertEqual(cfg1["default_radio0"]["disabled"], "0")
            self.assertGreaterEqual(len(cfg1["default_radio0"]["key"]), 16)

            out2, _ = self._run_generator(script, {
                "files": base_files,
                "uci": {},
                "urandomHex": "fedcba9876543210fedcba98",
            })
            cfg2 = parse_uci_batch(out2)
            self.assertNotEqual(cfg1["default_radio0"]["key"], cfg2["default_radio0"]["key"])

            # 3) Key generation failure must NOT bring up an open AP.
            fail_out, fail_err = self._run_generator(script, {
                "files": base_files,
                "uci": {},
                "urandomHex": "",
            })
            fail_cfg = parse_uci_batch(fail_out)
            for name, sec in fail_cfg.items():
                if sec.get(".type") == "wifi-iface":
                    self.assertNotEqual(sec.get("encryption"), "none")
                    self.assertTrue(sec.get("disabled") == "1" or sec.get("key"))
            self.assertTrue(fail_err or not fail_cfg)

    def test_existing_and_external_radios_keep_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = self._patched_script(Path(tmp))

            # Non-JZ07 board stays on upstream defaults.
            other_out, _ = self._run_generator(script, {
                "files": {
                    "/etc/board.json": json.dumps({
                        "model": {"id": "openstick,ufi003"},
                        "wlan": {"phy0": make_phy(WCNSS_PATH)},
                    }),
                    "/proc/device-tree/compatible": "openstick,ufi003\0qcom,msm8916\0",
                    "/sys/class/ieee80211/phy0/macaddress": "02:00:aa:bb:cc:dd\n",
                    "/sys/class/ieee80211/phy0/device/uevent": "DRIVER=wcn36xx\n",
                },
                "uci": {},
                "urandomHex": "0123456789abcdef01234567",
            })
            other_cfg = parse_uci_batch(other_out)
            self.assertEqual(other_cfg["default_radio0"]["ssid"], "ImmortalWrt")
            self.assertEqual(other_cfg["default_radio0"]["encryption"], "none")
            self.assertEqual(other_cfg["default_radio0"]["key"], "")

            # External USB Wi-Fi PHY on JZ07 stays on upstream defaults.
            ext_out, _ = self._run_generator(script, {
                "files": {
                    "/etc/board.json": json.dumps({
                        "model": {"id": "thwc,jz07uv10"},
                        "wlan": {"phy1": make_phy(USB_PATH)},
                    }),
                    "/proc/device-tree/compatible": "thwc,jz07uv10\0qcom,msm8916\0",
                    "/sys/class/ieee80211/phy1/macaddress": "02:00:11:22:33:44\n",
                    "/sys/class/ieee80211/phy1/device/uevent": "DRIVER=mt76x2u\n",
                },
                "uci": {},
                "urandomHex": "0123456789abcdef01234567",
            })
            ext_cfg = parse_uci_batch(ext_out)
            self.assertEqual(ext_cfg["default_radio0"]["ssid"], "ImmortalWrt")
            self.assertEqual(ext_cfg["default_radio0"]["encryption"], "none")

            # Existing user config (SSID, key, network, disabled) is preserved.
            existing_out, _ = self._run_generator(script, {
                "files": {
                    "/etc/board.json": json.dumps({
                        "model": {"id": "thwc,jz07uv10"},
                        "wlan": {"phy0": make_phy(WCNSS_PATH)},
                    }),
                    "/proc/device-tree/compatible": "thwc,jz07uv10\0qcom,msm8916\0",
                    "/sys/class/ieee80211/phy0/macaddress": "02:00:12:34:56:78\n",
                    "/sys/class/ieee80211/phy0/device/uevent": "DRIVER=wcn36xx\n",
                },
                "uci": {
                    "wireless": {
                        "radio0": {".type": "wifi-device", "path": WCNSS_PATH, "disabled": "1"},
                        "my_ap": {
                            ".type": "wifi-iface",
                            "device": "radio0",
                            "ssid": "CustomNet",
                            "key": "MySecretKey",
                            "disabled": "1",
                        },
                    }
                },
                "urandomHex": "0123456789abcdef01234567",
            })
            self.assertEqual(existing_out.strip(), "")

    def test_wifi_and_cellular_build_checks_are_wired(self):
        cfg = CONFIG.read_text("utf-8")
        for sym in (
            "CONFIG_PACKAGE_kmod-wcn36xx=y",
            "CONFIG_PACKAGE_kmod-qcom-rproc-wcnss=y",
            "CONFIG_PACKAGE_kmod-cfg80211=y",
            "CONFIG_PACKAGE_kmod-mac80211=y",
            "CONFIG_PACKAGE_wpad-basic-openssl=y",
            "CONFIG_PACKAGE_iw=y",
            "CONFIG_PACKAGE_modemmanager=y",
            "CONFIG_PACKAGE_luci-proto-modemmanager=y",
            "CONFIG_PACKAGE_rmtfs=y",
            "CONFIG_PACKAGE_qcom-msm8916-openstick-jz07uv10-wcnss-firmware=y",
            "CONFIG_PACKAGE_qcom-msm8916-wcnss-openstick-jz07uv10-nv=y",
        ):
            self.assertIn(sym, cfg)

        diy = DIY.read_text("utf-8")
        self.assertIn("msm89xx-jz07uv10-wifi-defaults.patch", diy)
        self.assertIn(MAC80211_REL, diy)

        wf = WORKFLOW.read_text("utf-8")
        for marker in ("wcn36xx.ko", "wcnss.mdt", "WCNSS_qcom_wlan_nv.bin", "qmi-modem-410-init"):
            self.assertIn(marker, wf)

        verify = VERIFY.read_text("utf-8")
        for pkg in ("kmod-wcn36xx", "kmod-qcom-rproc-wcnss", "wpad-basic-openssl", "iw", "qmi-modem-410-init", "rmtfs"):
            self.assertIn(f'"{pkg}"', verify)


if __name__ == "__main__":
    unittest.main()
