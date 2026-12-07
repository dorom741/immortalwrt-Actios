#!/usr/bin/env python3
"""从 FAT16 镜像中提取全部文件到目录。

用于两处：
1. 本地提取本机 QualcommPremiumTool_backup/NON-HLOS.bin 里的基带文件；
2. OpenWrt 包的 Build/Compile 阶段，从 upstream qcom-firmware tarball 里
   提取 openstick-jz02v10-modem.bin 的内容。

**刻意不依赖 mtools（mcopy）**：upstream qcom-firmware 的 Makefile 用 mcopy，
但 CI 构建环境未安装 mtools，会导致编译失败。本脚本是纯 Python3 实现，
无外部依赖。

FAT 参数从镜像的 BPB（BIOS Parameter Block）**动态解析**，不写死常量，
以免换一个 FAT 布局的镜像就静默算错偏移。

用法:
    python3 extract_fat.py <fat16_image> <out_dir>

输出: out_dir 下的文件名全部转小写（MBA.MBN -> mba.mbn），便于
      `modem.*` / `wcnss.*` / `mba.mbn` 通配安装。
"""

import os
import struct
import sys


class Fat16:
    """FAT16 文件系统参数与访问器（参数来自 BPB）。"""

    def __init__(self, data):
        self.data = data
        # BPB 布局（偏移从 0 开始）
        self.bytes_per_sector = struct.unpack("<H", data[11:13])[0]
        self.sectors_per_cluster = data[13]
        self.reserved_sectors = struct.unpack("<H", data[14:16])[0]
        self.num_fats = data[16]
        self.root_entries = struct.unpack("<H", data[17:19])[0]
        self.sectors_per_fat = struct.unpack("<H", data[22:24])[0]
        # 每簇扇区数
        self.sectors_per_cluster = self.sectors_per_cluster
        self.root_dir_sectors = self.root_entries // (self.bytes_per_sector // 32)
        self.fat_offset = self.reserved_sectors * self.bytes_per_sector
        self.root_offset = (
            self.reserved_sectors + self.num_fats * self.sectors_per_fat
        ) * self.bytes_per_sector
        self.data_offset = self.root_offset + self.root_dir_sectors * self.bytes_per_sector

    def fat_next(self, cluster):
        """返回 FAT 表中 cluster 的下一个簇号。"""
        pos = self.fat_offset + cluster * 2
        return struct.unpack("<H", self.data[pos:pos + 2])[0]

    def chain(self, start_cluster):
        """返回从 start_cluster 开始的簇链。"""
        out = []
        cluster = start_cluster
        seen = set()
        while 2 <= cluster < 0xFFF0:
            if cluster in seen:
                break  # 环形链保护
            seen.add(cluster)
            out.append(cluster)
            cluster = self.fat_next(cluster)
        return out

    def cluster_bytes(self, chain):
        """按簇链读取数据区内容。"""
        out = bytearray()
        span = self.sectors_per_cluster * self.bytes_per_sector
        for cluster in chain:
            off = self.data_offset + (cluster - 2) * span
            out += self.data[off:off + span]
        return bytes(out)

    def read_file(self, cluster, size):
        return self.cluster_bytes(self.chain(cluster))[:size]

    def root_entries_list(self):
        """返回根目录的所有目录项（32 字节原始块列表）。"""
        out = []
        for i in range(self.root_entries):
            off = self.root_offset + i * 32
            entry = self.data[off:off + 32]
            if len(entry) < 32:
                break
            out.append(entry)
        return out


def _decode_name(raw):
    """8.3 短文件名 -> 小写名。"""
    base = raw[:8].decode("latin1").rstrip().lower()
    ext = raw[8:11].decode("latin1").rstrip().lower()
    return f"{base}.{ext}" if ext else base


def extract_fat(fat16_image, out_dir):
    """把 fat16_image 里的所有文件平铺写到 out_dir，返回写出的文件名列表。"""
    with open(fat16_image, "rb") as f:
        data = f.read()

    os.makedirs(out_dir, exist_ok=True)
    fs = Fat16(data)

    # 根目录的第一个 entry 通常是指向实际内容目录的子目录（如名为 IMAGE）。
    # 若不存在子目录，则根目录本身就是内容目录。
    entries = fs.root_entries_list()
    if not entries:
        raise ValueError(f"{fat16_image}: 根目录为空")

    sub_cluster = struct.unpack("<H", entries[0][26:28])[0]
    if sub_cluster >= 2:
        dir_data = fs.cluster_bytes(fs.chain(sub_cluster))
    else:
        dir_data = b"".join(entries)

    written = []
    for i in range(len(dir_data) // 32):
        entry = dir_data[i * 32:(i + 1) * 32]
        first_byte = entry[0]
        if first_byte == 0x00:
            break  # 目录项结束
        if first_byte == 0xE5:
            continue  # 已删除
        attr = entry[11]
        if attr & 0x08:
            continue  # 长文件名项
        if attr & 0x10:
            continue  # 子目录
        name = _decode_name(entry[:11])
        if name in (".", ".."):
            continue
        cluster = struct.unpack("<H", entry[26:28])[0]
        size = struct.unpack("<I", entry[28:32])[0]
        if cluster < 2 or size == 0:
            continue
        content = fs.read_file(cluster, size)
        with open(os.path.join(out_dir, name), "wb") as f:
            f.write(content)
        written.append(name)

    return written


def main():
    if len(sys.argv) != 3:
        print("用法: extract_fat.py <fat16_image> <out_dir>")
        return 2
    written = extract_fat(sys.argv[1], sys.argv[2])
    print(f"提取 {len(written)} 个文件到 {sys.argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
