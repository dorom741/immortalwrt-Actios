#!/usr/bin/env python3
import unittest

from tools.configure_jz07uv10_rescue import (
    ALLOWED_PACKAGES,
    DIRECT_PACKAGES,
    TARGET_DEVICE,
    ConfigurationError,
    config_value,
    prepare_config,
    prune_packages,
    validate_config,
)


EXPECTED_DIRECT_PACKAGES = {
    "base-files",
    "busybox",
    "ip-tiny",
    "libustream-mbedtls",
    "procd",
    "rpcd",
    "rpcd-mod-ucode",
    "uci",
    "uhttpd",
    "uhttpd-mod-ubus",
}

EXPECTED_ALLOWED_PACKAGES = {
    "base-files",
    "busybox",
    "fstools",
    "fwtool",
    "ip-tiny",
    "jshn",
    "jsonfilter",
    "libblobmsg-json",
    "libc",
    "libgcc",
    "libjson-c",
    "libjson-script",
    "libmbedtls",
    "libnl-tiny",
    "libubox",
    "libubus",
    "libuci",
    "libucode",
    "libudebug",
    "libustream-mbedtls",
    "netifd",
    "openwrt-keyring",
    "procd",
    "procd-seccomp",
    "rpcd",
    "rpcd-mod-ucode",
    "ubox",
    "ubus",
    "ubusd",
    "uci",
    "ucode",
    "ucode-mod-fs",
    "ucode-mod-ubus",
    "ucode-mod-uci",
    "ucode-mod-uloop",
    "uhttpd",
    "uhttpd-mod-ubus",
    "usign",
}


def set_package(lines: list[str], name: str, value: str) -> list[str]:
    replacement = (
        f"CONFIG_PACKAGE_{name}=y"
        if value == "y"
        else f"CONFIG_PACKAGE_{name}=m"
        if value == "m"
        else f"# CONFIG_PACKAGE_{name} is not set"
    )
    output: list[str] = []
    found = False
    for line in lines:
        if (
            line.startswith(f"CONFIG_PACKAGE_{name}=")
            or line == f"# CONFIG_PACKAGE_{name} is not set"
        ):
            output.append(replacement)
            found = True
        else:
            output.append(line)
    if not found:
        output.append(replacement)
    return output


class RescueConfigTests(unittest.TestCase):
    @staticmethod
    def base_config() -> list[str]:
        return [
            TARGET_DEVICE,
            "CONFIG_TARGET_ROOTFS_INITRAMFS=y",
            "CONFIG_TARGET_INITRAMFS_COMPRESSION_NONE=y",
            "CONFIG_PACKAGE_base-files=y",
            "CONFIG_PACKAGE_busybox=y",
            "CONFIG_PACKAGE_ip-tiny=y",
            "CONFIG_PACKAGE_procd=y",
            "CONFIG_PACKAGE_rpcd=y",
            "CONFIG_PACKAGE_rpcd-mod-ucode=y",
            "CONFIG_PACKAGE_uci=y",
            "CONFIG_PACKAGE_uhttpd=y",
            "CONFIG_PACKAGE_uhttpd-mod-ubus=y",
            "CONFIG_PACKAGE_netifd=y",
            "CONFIG_PACKAGE_urandom-seed=y",
            "CONFIG_PACKAGE_luci=y",
            "CONFIG_PACKAGE_qcom-msm8916-modem-openstick-jz07uv10-firmware=y",
            "# CONFIG_PACKAGE_dropbear is not set",
        ]

    @staticmethod
    def final_config() -> list[str]:
        lines = [
            TARGET_DEVICE,
            "CONFIG_TARGET_ROOTFS_INITRAMFS=y",
            "# CONFIG_TARGET_ROOTFS_INITRAMFS_SEPARATE is not set",
            'CONFIG_EXTERNAL_CPIO=""',
            "# CONFIG_TARGET_INITRAMFS_FORCE is not set",
            "CONFIG_TARGET_INITRAMFS_COMPRESSION_GZIP=y",
        ]
        lines.extend(
            f"CONFIG_PACKAGE_{package}=y"
            for package in sorted(ALLOWED_PACKAGES)
        )
        lines.extend(
            f"# CONFIG_PACKAGE_{package} is not set"
            for package in ("dropbear", "ip-full", "luci", "urandom-seed")
        )
        return prepare_config(lines)

    def test_reviewed_package_allowlists_are_explicit(self):
        self.assertEqual(DIRECT_PACKAGES, EXPECTED_DIRECT_PACKAGES)
        self.assertEqual(ALLOWED_PACKAGES, EXPECTED_ALLOWED_PACKAGES)
        self.assertLessEqual(DIRECT_PACKAGES, ALLOWED_PACKAGES)
        self.assertEqual(len(ALLOWED_PACKAGES), 38)

    def test_prepare_selects_embedded_gzip_initramfs(self):
        lines = prepare_config(self.base_config())

        self.assertEqual(
            config_value(lines, "CONFIG_TARGET_ROOTFS_INITRAMFS"), "y"
        )
        self.assertEqual(
            config_value(lines, "CONFIG_TARGET_ROOTFS_INITRAMFS_SEPARATE"), "n"
        )
        self.assertEqual(
            config_value(lines, "CONFIG_TARGET_INITRAMFS_COMPRESSION_GZIP"), "y"
        )
        self.assertEqual(
            config_value(lines, "CONFIG_TARGET_INITRAMFS_COMPRESSION_NONE"), "n"
        )
        self.assertEqual(config_value(lines, "CONFIG_EXTERNAL_CPIO"), '""')
        self.assertEqual(config_value(lines, "CONFIG_TARGET_INITRAMFS_FORCE"), "n")

    def test_prune_disables_non_rescue_packages(self):
        lines, disabled = prune_packages(self.base_config())

        self.assertIn("luci", disabled)
        self.assertIn("netifd", disabled)
        self.assertIn("urandom-seed", disabled)
        self.assertIn(
            "qcom-msm8916-modem-openstick-jz07uv10-firmware", disabled
        )
        self.assertEqual(
            config_value(lines, "CONFIG_PACKAGE_luci"), "n"
        )
        self.assertEqual(
            config_value(lines, "CONFIG_PACKAGE_base-files"), "y"
        )

    def test_prune_adds_missing_direct_packages(self):
        lines = [TARGET_DEVICE]
        lines, _disabled = prune_packages(lines)

        for package in DIRECT_PACKAGES:
            self.assertEqual(config_value(lines, f"CONFIG_PACKAGE_{package}"), "y")

    def test_validate_accepts_exact_allowed_closure(self):
        lines = self.final_config()
        selected = validate_config(lines)

        self.assertEqual(set(selected), ALLOWED_PACKAGES)
        for package in ALLOWED_PACKAGES:
            self.assertEqual(
                config_value(lines, f"CONFIG_PACKAGE_{package}"), "y"
            )

    def test_validate_accepts_absent_unavailable_separate_initramfs_symbol(self):
        lines = [
            line
            for line in self.final_config()
            if line != "# CONFIG_TARGET_ROOTFS_INITRAMFS_SEPARATE is not set"
        ]

        selected = validate_config(lines)
        self.assertEqual(set(selected), ALLOWED_PACKAGES)

    def test_validate_rejects_external_cpio(self):
        lines = [
            "CONFIG_EXTERNAL_CPIO=/tmp/other.cpio"
            if line == 'CONFIG_EXTERNAL_CPIO=""'
            else line
            for line in self.final_config()
        ]

        with self.assertRaisesRegex(ConfigurationError, "EXTERNAL_CPIO"):
            validate_config(lines)

    def test_validate_rejects_forced_initramfs(self):
        lines = [
            "CONFIG_TARGET_INITRAMFS_FORCE=y"
            if line == "# CONFIG_TARGET_INITRAMFS_FORCE is not set"
            else line
            for line in self.final_config()
        ]

        with self.assertRaisesRegex(ConfigurationError, "INITRAMFS_FORCE"):
            validate_config(lines)

    def test_validate_rejects_per_device_rootfs(self):
        lines = self.final_config()
        lines.append("CONFIG_TARGET_PER_DEVICE_ROOTFS=y")

        with self.assertRaisesRegex(ConfigurationError, "PER_DEVICE_ROOTFS"):
            validate_config(lines)

    def test_validate_rejects_package_outside_allowed_closure(self):
        lines = set_package(self.final_config(), "luci", "y")

        with self.assertRaisesRegex(ConfigurationError, "outside the allowed closure"):
            validate_config(lines)

    def test_validate_rejects_module_in_allowed_closure(self):
        lines = set_package(self.final_config(), "uhttpd", "m")

        with self.assertRaisesRegex(ConfigurationError, "missing required y packages"):
            validate_config(lines)

    def test_validate_rejects_missing_allowed_package(self):
        lines = set_package(self.final_config(), "uhttpd", "n")

        with self.assertRaisesRegex(ConfigurationError, "missing required y packages"):
            validate_config(lines)


if __name__ == "__main__":
    unittest.main()
