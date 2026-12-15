#!/usr/bin/env python3
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from tools.build_jz07uv10_rescue_boot import (
    ANDROID_MAGIC,
    CMDLINE,
    FDT_MAGIC,
    PAGE_SIZE,
    make_rescue_boot,
    validate_kernel_config,
)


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
            "CONFIG_USB_CONFIGFS=y",
            "CONFIG_USB_CONFIGFS_RNDIS=y",
            "CONFIG_USB_F_RNDIS=y",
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


if __name__ == "__main__":
    unittest.main()
