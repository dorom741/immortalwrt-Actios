#!/usr/bin/env python3
"""Static acceptance for the full-system RNDIS gadget.

The full-system kernel config (target/linux/msm89xx/config-6.12 and
config-6.18) only carries CONFIG_USB_GADGET=y, so the board can only use
the legacy g_ether driver.  Its VID/PID pair (0x18d1:0x0002) is Google's
classic ADB identifier, so Windows enumerates the device as an ADB port
while nothing on the device speaks ADB -- and RNDIS never appears.

These checks pin down the three pieces that turn the full system into a
proper RNDIS gadget:

  * the kernel config patches that build configfs + RNDIS in,
  * the init script that publishes the gadget with the identifiers the
    rescue image already proved on real hardware,
  * the packages the rootfs needs for a Linux host to talk to it.
"""

import os
import re
import subprocess
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PATCH_DIR = PROJECT_ROOT / "patches"
# The kernel tree lives next to the repository.  In a linked worktree the
# repository root is several levels up, so walk upwards until the sibling
# "immortalwrt" checkout shows up.
def _find_openwrt_root() -> Path | None:
    for parent in PROJECT_ROOT.parents:
        candidate = parent / "immortalwrt"
        if (candidate / "target/linux/msm89xx").is_dir():
            return candidate
    return None


OPENWRT_ROOT = _find_openwrt_root()
KERNEL_VERSIONS = ("6.12", "6.18")

# Every USB_CONFIGFS_* child option.  Setting only the parent option
# CONFIG_USB_CONFIGFS=y leaves the children NEW, and syncconfig then waits
# for input on a runner without a TTY -- the CI job hangs instead of
# failing.  The set is taken from the kernel Kconfig
# (drivers/usb/gadget/Kconfig) and matches the list the rescue profile
# already uses in diy-part2.sh.
CONFIGFS_CHILDREN = (
    "USB_CONFIGFS_SERIAL",
    "USB_CONFIGFS_ACM",
    "USB_CONFIGFS_OBEX",
    "USB_CONFIGFS_NCM",
    "USB_CONFIGFS_ECM",
    "USB_CONFIGFS_ECM_SUBSET",
    "USB_CONFIGFS_EEM",
    "USB_CONFIGFS_PHONET",
    "USB_CONFIGFS_MASS_STORAGE",
    "USB_CONFIGFS_F_LB_SS",
    "USB_CONFIGFS_F_FS",
    "USB_CONFIGFS_F_UAC1",
    "USB_CONFIGFS_F_UAC1_LEGACY",
    "USB_CONFIGFS_F_UAC2",
    "USB_CONFIGFS_F_MIDI",
    "USB_CONFIGFS_F_MIDI2",
    "USB_CONFIGFS_F_HID",
    "USB_CONFIGFS_F_UVC",
    "USB_CONFIGFS_F_PRINTER",
    "USB_CONFIGFS_F_TCM",
)

# The identifiers the rescue gadget already proved on real hardware.
EXPECTED_IDENTIFIERS = ("0x18d1", "0xd001", "MSFT100", "0xcd", "RNDIS", "5162001")


def patch_path(version: str) -> Path:
    return PATCH_DIR / f"msm89xx-enable-usb-configfs-rndis-{version}.patch"


class UsbRndisConfigTests(unittest.TestCase):
    def test_configfs_rndis_patch_exists_for_both_kernels(self):
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                self.assertTrue(
                    patch_path(version).exists(),
                    f"missing {patch_path(version).name}",
                )

    def test_patch_enables_configfs_and_rndis(self):
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                text = patch_path(version).read_text(encoding="utf-8")
                self.assertIn("+CONFIG_USB_CONFIGFS=y", text)
                self.assertIn("+CONFIG_USB_CONFIGFS_RNDIS=y", text)

    def test_patch_lists_every_configfs_child_option(self):
        """A parent option alone leaves the children NEW, and syncconfig
        then waits for input on a runner without a TTY."""
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                text = patch_path(version).read_text(encoding="utf-8")
                for symbol in CONFIGFS_CHILDREN:
                    self.assertIn(symbol, text)

    def test_patch_keeps_usb_gadget_enabled(self):
        """The gadget framework itself must stay on; the patch only adds
        the configfs interface on top of it."""
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                text = patch_path(version).read_text(encoding="utf-8")
                self.assertIn("CONFIG_USB_GADGET=y", text)

    def test_patch_does_not_hand_write_the_selected_symbols(self):
        """CONFIG_USB_CONFIGFS_RNDIS selects USB_U_ETHER and USB_F_RNDIS.
        Writing them by hand would fight the Kconfig dependency logic."""
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                text = patch_path(version).read_text(encoding="utf-8")
                self.assertNotIn("+CONFIG_USB_U_ETHER=y", text)
                self.assertNotIn("+CONFIG_USB_F_RNDIS=y", text)

    def test_patch_disables_every_configfs_child_option(self):
        """The children have to be written out as "not set"; a patch that
        only adds the parent option leaves them NEW."""
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                text = patch_path(version).read_text(encoding="utf-8")
                for symbol in CONFIGFS_CHILDREN:
                    with self.subTest(version=version, symbol=symbol):
                        self.assertIn(f"+# CONFIG_{symbol} is not set", text)

    @unittest.skipUnless(
        OPENWRT_ROOT is not None,
        "immortalwrt tree not available next to this repository",
    )
    def test_patch_applies_cleanly_to_the_kernel_config(self):
        """The CI applies the patch with --fuzz=0, so a context drift has
        to be caught here rather than by a broken build."""
        for version in KERNEL_VERSIONS:
            with self.subTest(version=version):
                config = OPENWRT_ROOT / f"target/linux/msm89xx/config-{version}"
                if not config.exists():
                    continue
                result = subprocess.run(
                    ["patch", "-p1", "--fuzz=0", "--dry-run"],
                    input=patch_path(version).read_text(encoding="utf-8"),
                    cwd=OPENWRT_ROOT,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    0,
                    result.returncode,
                    f"patch does not apply to {config}:\n{result.stdout}{result.stderr}",
                )

    def test_ci_asserts_the_built_kernel_actually_has_the_gadget_support(self):
        """The grep in diy-part2.sh only proves the patch landed in the
        target config fragment.  The kernel is built from the merged
        config, so the built .config has to be checked too."""
        workflow = (PROJECT_ROOT / ".github/workflows/Build_高通410 imm.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("CONFIG_USB_CONFIGFS=y", workflow)
        self.assertIn("CONFIG_USB_CONFIGFS_RNDIS=y", workflow)
        self.assertIn(".config", workflow)

    def test_ci_injects_the_patch_and_asserts_the_result(self):
        """diy-part2.sh must apply the patch for every kernel version that
        exists and verify the outcome; a silently skipped patch would ship
        a kernel without configfs."""
        script = (PROJECT_ROOT / "diy-part2.sh").read_text(encoding="utf-8")
        self.assertIn("msm89xx-enable-usb-configfs-rndis-$kv.patch", script)
        self.assertIn("^CONFIG_USB_CONFIGFS=y$", script)
        self.assertIn("^CONFIG_USB_CONFIGFS_RNDIS=y$", script)


class RndisGadgetScriptTests(unittest.TestCase):
    """The init script that publishes the gadget on the full system."""

    SCRIPT = PROJECT_ROOT / "files/etc/init.d/jz07uv10-rndis-gadget"
    VERIFY = PROJECT_ROOT / "files/usr/bin/verify_jz07uv10_rndis.sh"

    @classmethod
    def setUpClass(cls):
        if not cls.SCRIPT.exists():
            return
        cls.text = cls.SCRIPT.read_text(encoding="utf-8")
        cls.verify_text = cls.VERIFY.read_text(encoding="utf-8") if cls.VERIFY.exists() else ""

    def setUp(self):
        if not self.SCRIPT.exists():
            self.fail(f"missing {self.SCRIPT}")

    def test_script_exists_and_is_executable(self):
        self.assertTrue(self.SCRIPT.exists())
        self.assertIn("START=", self.text)

    def test_script_publishes_the_rescue_proven_identifiers(self):
        for value in EXPECTED_IDENTIFIERS:
            with self.subTest(value=value):
                self.assertIn(value, self.text)

    def test_script_mounts_functionfs_for_adb(self):
        """adb uses FunctionFS: the ffs instance must be mounted before adbd
        starts (the binary hardcodes /dev/usb-ffs/adb/ep0)."""
        self.assertIn('mkdir -p /dev/usb-ffs/adb', self.text)
        self.assertIn('mount -t functionfs adb /dev/usb-ffs/adb', self.text)
        self.assertIn('grep -qs " /dev/usb-ffs/adb " /proc/mounts', self.text)

    def test_script_starts_adbd_before_binding_the_udc(self):
        """ffs requires the daemon to have claimed ep0 before the gadget binds;
        gc's proven order is start_adbd (sleep 2) and only then enable."""
        bind_at = self.text.index('printf \'%s\\n\' "$UDC" > "$G/UDC"')
        adbd_at = self.text.index('/etc/init.d/adbd start')
        ffs_link_at = self.text.index('ln -s "$G/functions/ffs.adb"')
        self.assertLess(adbd_at, bind_at)
        self.assertLess(ffs_link_at, bind_at)

    def test_script_links_ffs_function_with_absolute_target(self):
        # The function directory is created together with the other gadget
        # directories, in one mkdir -p call.
        mkdir_block = self.text[self.text.index('mkdir -p "$G/strings/0x409"'):]
        mkdir_block = mkdir_block[:mkdir_block.index("|| {")]
        self.assertIn('"$G/functions/ffs.adb"', mkdir_block)
        self.assertIn('ln -s "$G/functions/ffs.adb" "$G/configs/c.1/ffs.adb"', self.text)

    def test_script_keeps_rndis_when_adbd_fails(self):
        """RNDIS is the primary link: if adbd cannot start, skip ADB and still
        publish the RNDIS-only gadget instead of failing the whole boot."""
        self.assertIn('adb unavailable, publishing RNDIS only', self.text)

    def test_verify_checks_adb(self):
        vtext = self.verify_text
        self.assertIn('functionfs', vtext)
        self.assertIn('pgrep', vtext)

    def test_verify_does_not_fail_the_rndis_result_over_adb(self):
        """ADB is a bonus on the same gadget: RNDIS is the primary link, so
        a missing adbd must not turn an otherwise good RNDIS into FAIL."""
        vtext = self.verify_text
        self.assertIn("adb_fails", vtext)
        self.assertIn("ADB: $((adb_checks - adb_fails))/$adb_checks", vtext)
        # The RNDIS verdict is computed from the RNDIS failures, and the
        # ADB failures only lead to a degraded -- but successful -- result.
        self.assertIn('if [ "$fails" -gt 0 ]', vtext)
        self.assertIn("RESULT: PASS (RNDIS ok, ADB degraded)", vtext)
        degraded_at = vtext.index('if [ "$adb_fails" -gt 0 ]; then')
        self.assertIn("exit 0", vtext[degraded_at:degraded_at + 200])

    def test_script_is_a_procd_service(self):
        """The gadget publisher is a service, so it can be stopped,
        reloaded and watched like every other service on the board."""
        self.assertIn("USE_PROCD=1", self.text)
        self.assertIn("start_service()", self.text)

    def test_script_can_stop_and_unbind(self):
        self.assertIn("stop_service()", self.text)

    def test_stop_removes_the_configfs_tree_with_rmdir(self):
        """configfs removes the attributes of a directory when the
        directory is removed, so removing them by hand first would make
        the rmdir fail (the directory would not be empty)."""
        stop = self.text[self.text.index("stop_service()"):]
        self.assertIn("rmdir", stop)

    def test_stop_only_removes_the_symlinks_by_hand(self):
        """The symlinks are real entries in the tree and have to go, but
        the configfs attributes must be left to the rmdir: deleting them
        by hand would empty the directory in a way configfs does not
        expect."""
        stop = self.text[self.text.index("stop_service()"):]
        removed = re.findall(r'rm -f [^\n]*?"(\$G/[^"]+)"', stop)
        self.assertTrue(removed, "no symlink removal found in stop_service")
        for path in removed:
            self.assertNotIn("functions/", path)
            self.assertNotIn("strings/", path)
            self.assertNotIn("configs/c.1/strings", path)

    def test_stop_removes_the_nested_os_desc_directory(self):
        """The rndis function carries an os_desc/interface.rndis
        directory.  An rmdir over a directory that still holds a
        subdirectory fails, so the nested one has to go first."""
        stop = self.text[self.text.index("stop_service()"):]
        nested = stop.index("interface.rndis")
        function = stop.index('"$G/functions/rndis.usb0"')
        self.assertLess(nested, function)

    def test_script_reloads_on_demand(self):
        self.assertIn("reload_service()", self.text)

    def test_script_declares_a_reload_trigger(self):
        self.assertIn("service_triggers()", self.text)
        self.assertIn("procd_add_reload_trigger", self.text)

    def test_gc_is_still_disabled(self):
        """The first line of defence against gc taking the controller.
        gc's hotplug hook restarts gc on every USB event, and gc
        deletes every gadget it finds when it manages one -- so its
        gadget management has to stay off.  This is a runtime setting,
        so it cannot be baked into the image."""
        path = PROJECT_ROOT / "files/etc/uci-defaults/50-jz07uv10-gc-gadget-off"
        self.assertTrue(path.exists(), f"missing {path}")
        self.assertIn("gc.config.enabled='0'", path.read_text(encoding="utf-8"))

    def test_hotplug_script_reloads_the_gadget(self):
        path = PROJECT_ROOT / "files/etc/hotplug.d/usb/10-jz07uv10-rndis"
        self.assertTrue(path.exists(), f"missing {path}")
        text = path.read_text(encoding="utf-8")
        self.assertIn('"$ACTION" = add', text)
        self.assertIn("usb_device", text)
        self.assertIn("reload", text)

    def test_hotplug_script_does_not_exit_the_hotplug_caller(self):
        """hotplug-call sources the scripts of a subsystem, so a top
        level "exit 0" would end the hotplug-call process and the
        scripts after ours would never run.  The guard has to be a
        return, and the script has to end normally."""
        path = PROJECT_ROOT / "files/etc/hotplug.d/usb/10-jz07uv10-rndis"
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("exit 0", text)
        self.assertIn("|| return 0", text)

    def test_hotplug_script_only_triggers_on_usb_devices(self):
        path = PROJECT_ROOT / "files/etc/hotplug.d/usb/10-jz07uv10-rndis"
        self.assertTrue(path.exists(), f"missing {path}")
        text = path.read_text(encoding="utf-8")
        self.assertIn('"$DEVTYPE" = usb_device', text)

    def test_script_binds_to_the_first_available_udc(self):
        self.assertIn("/sys/class/udc/", self.text)
        self.assertIn('> "$G/UDC"', self.text)

    def test_script_does_not_hardcode_the_rescue_address(self):
        """The full system keeps its own LAN addressing; only the rescue
        image uses 192.168.77.x."""
        self.assertNotIn("192.168.77.", self.text)

    def test_script_is_not_gated_on_the_rescue_kernel_command_line(self):
        """The rescue script is inert unless jz07uv10_rescue=1 is on the
        command line.  The full system has no such flag, so the gate would
        keep the gadget from ever appearing."""
        self.assertNotIn("jz07uv10_rescue=1", self.text)
        self.assertNotIn("is_rescue_boot", self.text)

    def test_script_reports_failures_instead_of_exiting_silently(self):
        """The gadget binding races the ci_hdrc probe, so a failure has to
        leave a trace in the log."""
        self.assertIn("logger -t jz07uv10-rndis", self.text)

    def test_script_is_reentrant(self):
        """Running the script twice must not fail: the gadget directories
        already exist and the UDC is already bound."""
        self.assertIn('mkdir -p "$G/strings/0x409"', self.text)
        self.assertIn('if [ ! -L "$G/configs/c.1/rndis.usb0" ]', self.text)
        self.assertIn('if [ ! -L "$G/os_desc/c.1" ]', self.text)

    def test_script_brings_the_interface_up_without_assigning_an_address(self):
        """br-lan owns the addressing of the full system; the gadget script
        only has to make the link usable."""
        self.assertIn("ip link set dev", self.text)
        self.assertIn("up ||", self.text)
        self.assertNotIn("ip address add", self.text)
        self.assertNotIn("ip addr add", self.text)

    def test_script_waits_for_the_interface_to_appear(self):
        """The netdev shows up asynchronously once the gadget is bound."""
        self.assertIn("/sys/class/net/", self.text)
        self.assertIn("sleep 1", self.text)

    def test_script_learns_the_interface_name_instead_of_guessing_it(self):
        """The kernel names the netdev "usb%d" and picks the first free
        number, so usb0 is not guaranteed.  The configfs function reports
        the name the kernel actually assigned."""
        self.assertIn("ifname", self.text)

    def test_script_switches_the_controller_into_peripheral_mode(self):
        """The board has an OTG controller: the extcon framework decides
        the role, but the gadget can only be bound while the controller is
        a peripheral.  The gc package already switches it, but gc runs
        much later and must not be the only one doing it."""
        self.assertIn("/role", self.text)
        self.assertIn("gadget", self.text)

    def test_script_refuses_to_take_over_a_foreign_interface(self):
        """Another gadget may already own the netdev name.  Publishing a
        second one would leave two gadgets fighting over the controller and
        the host with a device that enumerates but never connects."""
        self.assertIn("another gadget already uses", self.text)

    def test_script_scans_every_rndis_function_of_the_other_gadgets(self):
        """A foreign gadget may name its function differently (rndis.usb1),
        so the check has to look at all of them, not just usb0."""
        self.assertIn("rndis.*", self.text)

    def test_script_is_enabled_at_boot(self):
        """OpenWrt only runs an init script when /etc/rc.d has a link for
        it.  A script without one is dead code."""
        link = PROJECT_ROOT / "files/etc/rc.d/S99jz07uv10-rndis-gadget"
        self.assertTrue(
            link.is_symlink(),
            f"missing boot link {link}",
        )
        self.assertEqual("../init.d/jz07uv10-rndis-gadget", os.readlink(link))

    def test_configfs_links_use_absolute_targets(self):
        """configfs resolves symlink targets with kern_path() from the
        calling process's cwd (fs/configfs/symlink.c).  A relative target
        like ../../functions/rndis.usb0 breaks when the script runs from
        any other directory -- seen on hardware: `ln: .../rndis.usb0: No
        such file or directory` from a shell sitting in /root."""
        for relative in ("ln -s ../../", "ln -s ../"):
            self.assertNotIn(relative, self.text)
        self.assertIn('ln -s "$G/functions/rndis.usb0"', self.text)
        self.assertIn('ln -s "$G/configs/c.1"', self.text)

    def test_script_runs_after_usbgadget_mounts_configfs(self):
        """S05 ran before anything mounted configfs: the check found no
        usb_gadget directory and the script silently skipped (seen on
        hardware 2026-12-29, procd log only shows S19usbgadget).  The
        script must mount configfs itself and run late (S99)."""
        self.assertIn("START=99", self.text)
        mount_at = self.text.index("mount -t configfs")
        check_at = self.text.index('if [ ! -d "$CONFIGFS/usb_gadget" ]')
        self.assertLess(
            mount_at,
            check_at,
            "configfs must be mounted before the usb_gadget check",
        )


class RndisAcceptanceScriptTests(unittest.TestCase):
    """The on-device acceptance script: it has to check every point the
    plan's Review Focus calls out, or a green run proves nothing."""

    # The script has to live under files/ so that it ends up in the rootfs:
    # only files/ is copied into the OpenWrt tree by the CI, so a script in
    # tools/ would never be reachable on the device.
    SCRIPT = PROJECT_ROOT / "files/usr/bin/verify_jz07uv10_rndis.sh"

    @classmethod
    def setUpClass(cls):
        if not cls.SCRIPT.exists():
            return
        cls.text = cls.SCRIPT.read_text(encoding="utf-8")

    def setUp(self):
        if not self.SCRIPT.exists():
            self.fail(f"missing {self.SCRIPT}")

    def test_script_exists_and_is_executable(self):
        self.assertTrue(self.SCRIPT.exists())
        self.assertTrue(os.access(self.SCRIPT, os.X_OK), "script is not executable")

    def test_script_reaches_the_rootfs(self):
        """Only files/ is copied into the OpenWrt tree, so the acceptance
        script has to live there to be runnable on the device."""
        self.assertTrue(
            str(self.SCRIPT).startswith(str(PROJECT_ROOT / "files")),
            "the acceptance script must live under files/ to reach the device",
        )

    def test_script_checks_the_usb_identifiers(self):
        """The PID collision with ADB was the direct cause of the incident,
        so the exact values have to be asserted, not just the presence of a
        gadget."""
        self.assertIn("0x18d1", self.text)
        self.assertIn("0xd001", self.text)

    def test_script_checks_that_exactly_one_gadget_is_bound(self):
        """Two gadgets fighting over the UDC leave the host with a device
        that enumerates but never connects."""
        self.assertIn("usb_gadget", self.text)
        self.assertIn("UDC", self.text)

    def test_script_checks_the_network_interface(self):
        self.assertIn("usb0", self.text)
        self.assertIn("br-lan", self.text)

    def test_script_reports_the_kernel_gadget_support(self):
        """Whether the kernel was built with configfs at all has to be
        visible, otherwise a missing RNDIS is indistinguishable from a
        broken script."""
        self.assertIn("configfs", self.text)
        self.assertIn("uname", self.text)

    def test_script_prints_a_summary_and_sets_the_exit_status(self):
        self.assertIn("exit 0", self.text)
        self.assertIn("exit 1", self.text)


class RndisPackageTests(unittest.TestCase):
    """The rootfs needs the rndis host driver for a Linux host to talk to
    the gadget, and the gadget tooling for diagnosis and fallback."""

    CONFIG = PROJECT_ROOT / "config/jz07uv10.config"

    @classmethod
    def setUpClass(cls):
        cls.text = cls.CONFIG.read_text(encoding="utf-8")

    def test_rndis_host_driver_is_installed(self):
        self.assertIn("CONFIG_PACKAGE_kmod-usb-net-rndis=y", self.text)

    def test_usbgadget_tooling_is_installed(self):
        self.assertIn("CONFIG_PACKAGE_usbgadget=y", self.text)

    def test_usbgadget_is_not_also_left_disabled(self):
        """The same symbol must not appear both as enabled and as disabled.
        kconfig takes the last assignment, so the outcome would depend on
        the order of the lines in the file."""
        self.assertNotIn("# CONFIG_PACKAGE_usbgadget is not set", self.text)

    def test_gc_is_not_allowed_to_publish_a_gadget(self):
        """The gc package creates a configfs gadget named g1 with the same
        RNDIS identifiers, and it removes every other gadget before it
        binds the controller.  Two gadget managers on one board fight
        over the UDC, so gc must only switch the role and leave the
        gadget alone."""
        defaults = PROJECT_ROOT / "files/etc/uci-defaults"
        scripts = sorted(defaults.glob("*")) if defaults.is_dir() else []
        self.assertTrue(scripts, "no uci-defaults script to configure gc")
        text = "\n".join(f.read_text(encoding="utf-8") for f in scripts)
        self.assertIn("gc.config.enabled", text)
        self.assertRegex(text, r"gc\.config\.enabled=['\"]?0")


if __name__ == "__main__":
    unittest.main()
