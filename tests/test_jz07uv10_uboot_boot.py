#!/usr/bin/env python3
"""Static acceptance for the U-Boot-bootable JZ07U_V10 boot image builder.

U-Boot's ARM boot path hands the kernel its device tree through a register
and panics with "FDT and ATAGS support not compiled in" when the Android
boot image carries no device tree (arch/arm/lib/bootm.c, boot_prep_linux).

The OpenWrt msm89xx pipeline (kernel-bin | gzip | append-dtb) leaves the
device tree appended to the kernel payload where U-Boot never looks, and the
combined lk2nd + qhypstub + OS image keeps the OS payload behind a 512 KiB
lk2nd prefix.  Neither is bootable by this board's U-Boot: the December 2026
CI image reset the board with exactly that panic.

The builder rewrites the OS payload into the layout the rescue image already
proved on hardware -- Android v0 header, the gzip kernel stream in the kernel
area, the device tree in the second-stage area -- both from the combined CI
image and from the plain OpenWrt boot image the CI already unpacks.
"""

import gzip
import importlib.util
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TOOL = PROJECT_ROOT / "tools/build_jz07uv10_uboot_boot.py"
COMBINER = PROJECT_ROOT / "tools/build_jz07uv10_boot.py"

BOOT_MAGIC = b"ANDROID!"
FDT_MAGIC = b"\xd0\x0d\xfe\xed"
ARM64_IMAGE_MAGIC = b"ARM\x64"
PAGE_SIZE = 2048
LK2ND_OFFSET = 512 * 1024
BOOT_PARTITION_SIZE = 16 * 1024 * 1024
BOOTCMD_SECTORS = 10292

# The kernel command line the msm89xx-add-jz07uv10-device.patch installs.
JZ_CMDLINE = (
    "earlycon=msm_serial_dm,0x078b0000 console=ttyMSM0,115200 "
    "root=/dev/mmcblk0p23 rw rootwait"
)


def _load_combiner():
    spec = importlib.util.spec_from_file_location("build_jz07uv10_boot", COMBINER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _align(value: int, alignment: int = PAGE_SIZE) -> int:
    return (value + alignment - 1) // alignment * alignment


def make_image(size: int = 8192) -> bytes:
    """A minimal ARM64 kernel Image (only the header magic matters here)."""
    image = bytearray(size)
    image[0x38:0x3C] = ARM64_IMAGE_MAGIC
    return bytes(image)


def make_dtb(size: int = 0x200, compatible: bytes = b"thwc,jz07uv10\0qcom,msm8916\0"):
    """A minimal flattened device tree carrying the JZ07U compatible strings."""
    dtb = bytearray(size)
    dtb[0:4] = FDT_MAGIC
    struct.pack_into(">I", dtb, 4, size)
    dtb[0x40 : 0x40 + len(compatible)] = compatible
    return bytes(dtb)


def make_kernel_blob(image: bytes, dtb: bytes) -> bytes:
    """The OpenWrt msm89xx kernel payload: gzip(Image) with the DTB appended."""
    return gzip.compress(image) + dtb


def make_android_boot(kernel_blob: bytes, cmdline: str, second: bytes = b"") -> bytes:
    """An Android v0 boot image laid out like mkbootimg --base 0x80000000."""
    header = bytearray(PAGE_SIZE)
    header[0:8] = BOOT_MAGIC
    struct.pack_into("<I", header, 8, len(kernel_blob))
    struct.pack_into("<I", header, 12, 0x80008000)  # kernel_addr
    struct.pack_into("<I", header, 24, len(second))
    struct.pack_into("<I", header, 28, 0x80F00000)  # second_addr
    struct.pack_into("<I", header, 32, 0x80000100)  # tags_addr
    struct.pack_into("<I", header, 36, PAGE_SIZE)
    header[64 : 64 + len(cmdline)] = cmdline.encode()

    output = bytearray(PAGE_SIZE + _align(len(kernel_blob)) + _align(len(second)))
    output[:PAGE_SIZE] = header
    output[PAGE_SIZE : PAGE_SIZE + len(kernel_blob)] = kernel_blob
    second_start = PAGE_SIZE + _align(len(kernel_blob))
    output[second_start : second_start + len(second)] = second
    return bytes(output)


def make_openwrt_boot(image: bytes, dtb: bytes, cmdline: str = JZ_CMDLINE) -> bytes:
    """The msm89xx pipeline output: DTB appended, no second stage."""
    return make_android_boot(make_kernel_blob(image, dtb), cmdline)


def make_combined(directory: Path, image: bytes, dtb: bytes) -> Path:
    """A real combined lk2nd + qhypstub + OS image, built by the CI combiner."""
    combiner = _load_combiner()
    lk2nd = directory / "lk2nd.img"
    lk2nd.write_bytes(make_android_boot(bytes(300_000), "lk2nd"))
    qhypstub = directory / "qhypstub.bin"
    qhypstub.write_bytes(b"qhypstub" + bytes(4096 - 8))
    os_boot = directory / "openwrt-boot.img"
    os_boot.write_bytes(make_openwrt_boot(image, dtb))
    combined = directory / "boot.img"
    combiner.build_combined_boot(lk2nd, qhypstub, os_boot, combined)
    return combined


def run_tool(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args], capture_output=True, text=True
    )


def read_header(data: bytes) -> dict:
    return {
        "kernel_size": struct.unpack_from("<I", data, 8)[0],
        "kernel_addr": struct.unpack_from("<I", data, 12)[0],
        "ramdisk_size": struct.unpack_from("<I", data, 16)[0],
        "second_size": struct.unpack_from("<I", data, 24)[0],
        "second_addr": struct.unpack_from("<I", data, 28)[0],
        "page_size": struct.unpack_from("<I", data, 36)[0],
        "header_version": struct.unpack_from("<I", data, 40)[0],
        "cmdline": data[64:576].split(b"\0")[0].decode(),
    }


def second_stage(data: bytes) -> bytes:
    header = read_header(data)
    start = PAGE_SIZE + _align(header["kernel_size"])
    return data[start : start + header["second_size"]]


def kernel_blob(data: bytes) -> bytes:
    header = read_header(data)
    return data[PAGE_SIZE : PAGE_SIZE + header["kernel_size"]]


class FromCombinedTests(unittest.TestCase):
    """--from-combined: the local escape hatch for the December CI image."""

    @classmethod
    def setUpClass(cls):
        if not COMBINER.exists():
            return
        cls.image = make_image()
        cls.dtb = make_dtb()
        with tempfile.TemporaryDirectory() as tmp:
            cls.combined_bytes = make_combined(
                Path(tmp), cls.image, cls.dtb
            ).read_bytes()

    def setUp(self):
        if not COMBINER.exists():
            self.fail(f"missing {COMBINER}")
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self.tmp.name)
        self.combined = self.directory / "boot.img"
        self.combined.write_bytes(self.combined_bytes)
        self.output = self.directory / "boot-uboot.img"

    def tearDown(self):
        self.tmp.cleanup()

    def test_rebuilds_the_os_payload_into_the_second_stage_layout(self):
        result = run_tool(
            "--from-combined", str(self.combined), "--output", str(self.output)
        )
        self.assertEqual(0, result.returncode, result.stderr)

        data = self.output.read_bytes()
        self.assertTrue(data.startswith(BOOT_MAGIC))
        header = read_header(data)
        self.assertEqual(0, header["header_version"])
        self.assertEqual(len(self.dtb), header["second_size"])
        self.assertEqual(self.dtb, second_stage(data))
        self.assertIn("root=/dev/mmcblk0p23", header["cmdline"])
        self.assertEqual(0x80008000, header["kernel_addr"])
        self.assertEqual(PAGE_SIZE, header["page_size"])
        self.assertEqual(0, header["ramdisk_size"])

    def test_kernel_area_keeps_the_gzip_stream_and_decompresses_to_the_image(self):
        run_tool("--from-combined", str(self.combined), "--output", str(self.output))
        data = self.output.read_bytes()

        blob = kernel_blob(data)
        self.assertEqual(0x1F, blob[0])
        self.assertEqual(0x8B, blob[1])
        image = gzip.decompress(blob)
        self.assertEqual(self.image, image)

    def test_output_matches_the_direct_os_boot_mode(self):
        os_boot = self.directory / "openwrt-boot.img"
        os_boot.write_bytes(make_openwrt_boot(self.image, self.dtb))

        from_combined = self.directory / "a.img"
        direct = self.directory / "b.img"
        result_a = run_tool(
            "--from-combined", str(self.combined), "--output", str(from_combined)
        )
        result_b = run_tool("--os-boot", str(os_boot), "--output", str(direct))
        self.assertEqual(0, result_a.returncode, result_a.stderr)
        self.assertEqual(0, result_b.returncode, result_b.stderr)
        self.assertEqual(from_combined.read_bytes(), direct.read_bytes())

    def test_reports_the_bootcmd_window_fit(self):
        result = run_tool(
            "--from-combined", str(self.combined), "--output", str(self.output)
        )
        self.assertIn(str(BOOTCMD_SECTORS), result.stdout)
        self.assertIn("fits", result.stdout)

    def test_warns_when_larger_than_the_bootcmd_window(self):
        big_image = __import__("os").urandom(6_000_000)
        big_image = big_image[:0x38] + ARM64_IMAGE_MAGIC + big_image[0x3C:]
        combined = self.directory / "big.img"
        combined.write_bytes(
            make_combined(self.directory, big_image, self.dtb).read_bytes()
        )
        output = self.directory / "big-uboot.img"

        result = run_tool("--from-combined", str(combined), "--output", str(output))
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertGreater(output.stat().st_size, BOOTCMD_SECTORS * 512)
        self.assertIn(str(BOOTCMD_SECTORS), result.stdout)
        self.assertIn("does not fit", result.stdout)

    def test_rejects_a_combined_image_without_an_os_payload(self):
        truncated = self.directory / "truncated.img"
        truncated.write_bytes(self.combined_bytes[:400 * 1024])
        result = run_tool(
            "--from-combined", str(truncated), "--output", str(self.output)
        )
        self.assertNotEqual(0, result.returncode)
        self.assertIn("512 KiB", result.stderr)

    def test_rejects_non_android_input(self):
        garbage = self.directory / "garbage.img"
        garbage.write_bytes(b"not a boot image" * 256)
        result = run_tool("--from-combined", str(garbage), "--output", str(self.output))
        self.assertNotEqual(0, result.returncode)
        self.assertIn("not an Android boot image", result.stderr)


class OsBootTests(unittest.TestCase):
    """--os-boot: the CI consumes the unpacked msm89xx boot image directly."""

    @classmethod
    def setUpClass(cls):
        cls.image = make_image()
        cls.dtb = make_dtb()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self.tmp.name)
        self.output = self.directory / "boot-uboot.img"

    def tearDown(self):
        self.tmp.cleanup()

    def _write_os_boot(self, kernel_blob: bytes, cmdline: str = JZ_CMDLINE,
                       second: bytes = b"") -> Path:
        os_boot = self.directory / "openwrt-boot.img"
        os_boot.write_bytes(make_android_boot(kernel_blob, cmdline, second))
        return os_boot

    def test_moves_the_appended_fdt_into_the_second_stage(self):
        os_boot = self._write_os_boot(make_kernel_blob(self.image, self.dtb))
        result = run_tool("--os-boot", str(os_boot), "--output", str(self.output))
        self.assertEqual(0, result.returncode, result.stderr)

        data = self.output.read_bytes()
        header = read_header(data)
        self.assertEqual(len(self.dtb), header["second_size"])
        self.assertEqual(self.dtb, second_stage(data))
        self.assertEqual(0, header["header_version"])
        self.assertEqual(gzip.compress(self.image), kernel_blob(data))
        self.assertIn("root=/dev/mmcblk0p23", header["cmdline"])

    def test_default_cmdline_is_kept_from_the_template(self):
        os_boot = self._write_os_boot(make_kernel_blob(self.image, self.dtb))
        run_tool("--os-boot", str(os_boot), "--output", str(self.output))
        self.assertEqual(JZ_CMDLINE, read_header(self.output.read_bytes())["cmdline"])

    def test_cmdline_override(self):
        os_boot = self._write_os_boot(make_kernel_blob(self.image, self.dtb))
        override = "console=ttyMSM0,115200 root=/dev/mmcblk0p23 rw"
        result = run_tool(
            "--os-boot", str(os_boot), "--cmdline", override,
            "--output", str(self.output),
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(override, read_header(self.output.read_bytes())["cmdline"])

    def test_rejects_a_kernel_without_a_gzip_stream(self):
        os_boot = self._write_os_boot(b"raw kernel without compression" * 16)
        result = run_tool("--os-boot", str(os_boot), "--output", str(self.output))
        self.assertNotEqual(0, result.returncode)
        self.assertIn("gzip", result.stderr)

    def test_rejects_a_missing_appended_fdt(self):
        os_boot = self._write_os_boot(gzip.compress(self.image))
        result = run_tool("--os-boot", str(os_boot), "--output", str(self.output))
        self.assertNotEqual(0, result.returncode)
        self.assertIn("FDT", result.stderr)

    def test_rejects_a_foreign_device_tree(self):
        foreign = make_dtb(compatible=b"qcom,other-board\0")
        os_boot = self._write_os_boot(make_kernel_blob(self.image, foreign))
        result = run_tool("--os-boot", str(os_boot), "--output", str(self.output))
        self.assertNotEqual(0, result.returncode)
        self.assertIn("JZ07U_V10", result.stderr)

    def test_rejects_a_wrong_root_device(self):
        os_boot = self._write_os_boot(
            make_kernel_blob(self.image, self.dtb),
            cmdline="console=tty0 root=/dev/mmcblk0p14 rw",
        )
        result = run_tool("--os-boot", str(os_boot), "--output", str(self.output))
        self.assertNotEqual(0, result.returncode)
        self.assertIn("/dev/mmcblk0p23", result.stderr)

    def test_rejects_an_input_that_already_has_a_second_stage(self):
        os_boot = self._write_os_boot(
            make_kernel_blob(self.image, self.dtb), second=self.dtb
        )
        result = run_tool("--os-boot", str(os_boot), "--output", str(self.output))
        self.assertNotEqual(0, result.returncode)
        self.assertIn("second", result.stderr)

    def test_rejects_oversized_output(self):
        big = __import__("os").urandom(17 * 1024 * 1024)
        big = big[:0x38] + ARM64_IMAGE_MAGIC + big[0x3C:]
        os_boot = self._write_os_boot(make_kernel_blob(big, self.dtb))
        result = run_tool("--os-boot", str(os_boot), "--output", str(self.output))
        self.assertNotEqual(0, result.returncode)
        self.assertIn("16 MiB", result.stderr)


if __name__ == "__main__":
    unittest.main()
