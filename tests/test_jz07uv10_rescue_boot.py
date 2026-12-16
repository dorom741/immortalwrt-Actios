#!/usr/bin/env python3
import stat
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from tools.build_jz07uv10_rescue_boot import (
    ANDROID_MAGIC,
    CMDLINE,
    FDT_MAGIC,
    GZIP_MAGIC,
    PAGE_SIZE,
    INITRAMFS_REQUIRED_PATHS,
    RescueImageTooLargeError,
    make_rescue_boot,
    validate_initramfs_contents,
    validate_initramfs_payload,
    validate_kernel_config,
    write_report,
)


def align4(value: int) -> int:
    return (value + 3) & ~3


def make_newc_cpio(entries: dict[str, tuple[int, bytes]]) -> bytes:
    archive = bytearray()
    for name, (mode, data) in entries.items():
        encoded_name = name.encode("utf-8") + b"\0"
        fields = (
            0,
            mode,
            0,
            0,
            1,
            0,
            len(data),
            0,
            0,
            0,
            0,
            len(encoded_name),
            0,
        )
        header = "070701" + "".join(f"{field:08x}" for field in fields)
        entry = header.encode("ascii") + encoded_name
        entry += b"\0" * (align4(len(entry)) - len(entry))
        entry += data
        entry += b"\0" * (align4(len(data)) - len(data))
        archive.extend(entry)

    encoded_name = b"TRAILER!!!\0"
    trailer_fields = (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(encoded_name), 0)
    header = "070701" + "".join(f"{field:08x}" for field in trailer_fields)
    trailer = header.encode("ascii") + encoded_name
    trailer += b"\0" * (align4(len(trailer)) - len(trailer))
    archive.extend(trailer)
    return bytes(archive)


class RescueBootImageTests(unittest.TestCase):
    @staticmethod
    def make_template() -> bytes:
        header = bytearray(PAGE_SIZE)
        header[:8] = ANDROID_MAGIC
        struct.pack_into("<I", header, 8, 1)
        struct.pack_into("<I", header, 12, 0x80008000)
        struct.pack_into("<I", header, 16, 0)
        struct.pack_into("<I", header, 20, 0x82000000)
        struct.pack_into("<I", header, 24, 0)
        struct.pack_into("<I", header, 28, 0x81F00000)
        struct.pack_into("<I", header, 32, 0x81E00000)
        struct.pack_into("<I", header, 36, PAGE_SIZE)
        struct.pack_into("<I", header, 40, 0)
        header[64:64 + len(b"root=/dev/mmcblk0p23 rw rootwait")] = (
            b"root=/dev/mmcblk0p23 rw rootwait"
        )
        return bytes(header)

    @staticmethod
    def gzip(data: bytes) -> bytes:
        compressor = zlib.compressobj(wbits=16 + zlib.MAX_WBITS)
        return compressor.compress(data) + compressor.flush()

    @classmethod
    def make_required_cpio_entries(cls) -> dict[str, tuple[int, bytes]]:
        regular_mode = stat.S_IFREG | 0o755
        entries = {
            path: (regular_mode, b"fixture")
            for path in INITRAMFS_REQUIRED_PATHS
        }
        entries["sbin/ip"] = (
            stat.S_IFLNK | 0o777,
            b"/usr/libexec/ip-tiny",
        )
        return entries

    @classmethod
    def make_kernel_artifact(cls) -> tuple[bytes, bytes]:
        image = bytearray(256)
        image[0x38:0x3C] = b"ARM\x64"
        image.extend(b"070701initramfs-fixture")
        dtb_body = b"fixture:thwc,jz07uv10\0qcom,msm8916\0"
        dtb = FDT_MAGIC + struct.pack(">I", 8 + len(dtb_body)) + dtb_body
        return cls.gzip(bytes(image)) + dtb, dtb

    def test_builds_android_v0_with_fdt_in_second_stage(self):
        kernel, dtb = self.make_kernel_artifact()
        image, info = make_rescue_boot(self.make_template(), kernel)

        self.assertEqual(image[:8], ANDROID_MAGIC)
        self.assertEqual(struct.unpack_from("<I", image, 8)[0], info["kernel_size"])
        self.assertEqual(struct.unpack_from("<I", image, 16)[0], 0)
        self.assertEqual(struct.unpack_from("<I", image, 24)[0], len(dtb))
        self.assertEqual(struct.unpack_from("<I", image, 36)[0], PAGE_SIZE)
        self.assertEqual(struct.unpack_from("<I", image, 40)[0], 0)

        cmdline = image[64:576].split(b"\0", 1)[0].decode()
        self.assertEqual(cmdline, CMDLINE)
        self.assertNotIn("/dev/mmcblk0p23", cmdline)

        kernel_size = struct.unpack_from("<I", image, 8)[0]
        second_size = struct.unpack_from("<I", image, 24)[0]
        second_offset = PAGE_SIZE + ((kernel_size + PAGE_SIZE - 1) // PAGE_SIZE) * PAGE_SIZE
        self.assertEqual(image[second_offset:second_offset + second_size], dtb)

    def test_rejects_non_jz07_device_tree(self):
        kernel, _dtb = self.make_kernel_artifact()
        dtb_body = b"other,board\0qcom,msm8916\0"
        wrong_dtb = FDT_MAGIC + struct.pack(">I", 8 + len(dtb_body)) + dtb_body
        image = bytearray(256)
        image[0x38:0x3C] = b"ARM\x64"
        with self.assertRaisesRegex(ValueError, "not the JZ07U_V10"):
            make_rescue_boot(self.make_template(), self.gzip(bytes(image)) + wrong_dtb)

    def test_rejects_non_android_template(self):
        kernel, _dtb = self.make_kernel_artifact()
        with self.assertRaisesRegex(ValueError, "not an Android boot image"):
            make_rescue_boot(bytes(PAGE_SIZE), kernel)

    def test_requires_usb_gadget_and_pm8916_watchdog_kernel_options(self):
        required = (
            "CONFIG_BLK_DEV_INITRD=y",
            "CONFIG_INITRAMFS_COMPRESSION_GZIP=y",
            "CONFIG_RD_GZIP=y",
            "CONFIG_CONFIGFS_FS=y",
            "CONFIG_USB_CONFIGFS=y",
            "CONFIG_USB_CONFIGFS_RNDIS=y",
            "CONFIG_USB_F_RNDIS=y",
            "CONFIG_USB_GADGET=y",
            "CONFIG_USB_U_ETHER=y",
            "CONFIG_USB_CHIPIDEA_UDC=y",
            "CONFIG_PM8916_WATCHDOG=y",
            "CONFIG_WATCHDOG=y",
        )
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / ".config"
            config.write_text("\n".join(required) + "\n", encoding="utf-8")
            validate_kernel_config(config)
            config.write_text("CONFIG_USB_CONFIGFS=y\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing rescue requirements"):
                validate_kernel_config(config)

    def test_rejects_kernel_without_arm64_image_header(self):
        _kernel, dtb = self.make_kernel_artifact()
        with self.assertRaisesRegex(ValueError, "ARM64 Image header"):
            make_rescue_boot(self.make_template(), self.gzip(bytes(256)) + dtb)

    def test_reports_size_breakdown_and_download_headroom(self):
        kernel, dtb = self.make_kernel_artifact()
        image, info = make_rescue_boot(self.make_template(), kernel)

        self.assertEqual(info["kernel_size"], len(kernel) - len(dtb))
        self.assertEqual(info["kernel_artifact_size"], len(kernel))
        self.assertEqual(info["dtb_size"], len(dtb))
        self.assertEqual(info["image_size"], len(image))
        self.assertEqual(
            info["download_headroom"], info["download_limit"] - len(image)
        )
        self.assertGreater(info["kernel_payload_decompressed_size"], 0)

    def test_rejects_image_above_download_limit_with_metrics(self):
        kernel, _dtb = self.make_kernel_artifact()
        with patch(
            "tools.build_jz07uv10_rescue_boot.MAX_FASTBOOT_DOWNLOAD", 512
        ):
            with self.assertRaises(RescueImageTooLargeError) as raised:
                make_rescue_boot(self.make_template(), kernel)

        self.assertGreater(raised.exception.info["image_size"], 512)
        self.assertLess(raised.exception.info["download_headroom"], 0)

    def test_rejects_image_exactly_at_download_limit(self):
        kernel, _dtb = self.make_kernel_artifact()
        image, _info = make_rescue_boot(self.make_template(), kernel)

        with patch(
            "tools.build_jz07uv10_rescue_boot.MAX_FASTBOOT_DOWNLOAD",
            len(image),
        ):
            with self.assertRaises(RescueImageTooLargeError):
                make_rescue_boot(self.make_template(), kernel)

    def test_requires_gzip_compressed_initramfs_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = Path(directory) / "initramfs_inc_data"
            payload.write_bytes(self.gzip(b"rootfs"))
            self.assertEqual(validate_initramfs_payload(payload), "gzip")

            payload.write_bytes(b"070701" + b"payload")
            with self.assertRaisesRegex(ValueError, "uncompressed cpio"):
                validate_initramfs_payload(payload)

    def test_rejects_truncated_or_trailing_gzip_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = Path(directory) / "initramfs_inc_data"

            payload.write_bytes(GZIP_MAGIC)
            with self.assertRaisesRegex(ValueError, "gzip"):
                validate_initramfs_payload(payload)

            payload.write_bytes(self.gzip(b"rootfs")[:-4])
            with self.assertRaisesRegex(ValueError, "truncated gzip"):
                validate_initramfs_payload(payload)

            payload.write_bytes(self.gzip(b"rootfs") + b"trailing")
            with self.assertRaisesRegex(ValueError, "trailing data"):
                validate_initramfs_payload(payload)

    def test_rejects_payload_that_does_not_match_raw_cpio(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = Path(directory) / "initramfs_inc_data"
            cpio = Path(directory) / "initramfs.cpio"
            payload.write_bytes(self.gzip(b"rootfs"))
            cpio.write_bytes(b"different-rootfs")

            with self.assertRaisesRegex(ValueError, "does not match"):
                validate_initramfs_payload(payload, cpio)

    def test_requires_rescue_runtime_files_in_initramfs(self):
        self.assertIn("lib/libustream-ssl.so", INITRAMFS_REQUIRED_PATHS)
        with tempfile.TemporaryDirectory() as directory:
            cpio = Path(directory) / "initramfs.cpio"
            cpio.write_bytes(
                make_newc_cpio(self.make_required_cpio_entries())
            )

            count = validate_initramfs_contents(cpio)
            self.assertEqual(count, len(INITRAMFS_REQUIRED_PATHS))

    def test_rejects_missing_rescue_runtime_file(self):
        with tempfile.TemporaryDirectory() as directory:
            entries = self.make_required_cpio_entries()
            del entries["sbin/uci"]
            cpio = Path(directory) / "initramfs.cpio"
            cpio.write_bytes(make_newc_cpio(entries))

            with self.assertRaisesRegex(ValueError, "sbin/uci"):
                validate_initramfs_contents(cpio)

    def test_rejects_ip_command_not_using_ip_tiny(self):
        with tempfile.TemporaryDirectory() as directory:
            entries = self.make_required_cpio_entries()
            entries["sbin/ip"] = (stat.S_IFLNK | 0o777, b"/usr/libexec/ip-full")
            cpio = Path(directory) / "initramfs.cpio"
            cpio.write_bytes(make_newc_cpio(entries))

            with self.assertRaisesRegex(ValueError, "expected ip-tiny"):
                validate_initramfs_contents(cpio)

    def test_writes_machine_readable_report(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "BUILD-MANIFEST.txt"
            write_report(report, {"image_size": 123}, "ok")
            self.assertEqual(
                report.read_text(encoding="utf-8"),
                "report_version=1\nstatus=ok\nimage_size=123\n",
            )


if __name__ == "__main__":
    unittest.main()
