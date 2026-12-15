# JZ07U_V10 9008 诊断清单

本文件是诊断说明，不是“已验证可刷机”承诺。当前没有 UART 和成功启动证据；每次只改变一个变量，并保留原厂 Android 回退能力。**不要加载 `patch0.xml`，不要改 GPT，不要刷真实 `hyp` 分区。**

## 1. 文件用途

ZIP 内：

- `boot.img`：lk2nd + 虚拟 qhypstub 槽 + 位于 boot+512KiB 的 OpenWrt boot，供完整合并镜像测试。
- `openwrt-boot.img`：仅 Linux 内核和 DTB，供 lk2nd `fastboot boot` 或 `fastboot flash boot` 使用。
- `lk2nd.img`：原始二级引导器，供 D0 独立验证。
- `system.img`：768MiB 展开尺寸的 Android sparse/ext4 rootfs。
- `rawprogram.xml`：完整合并 boot + sparse system 两项清单。

Release 独立资产（不在 ZIP 内）：

- `rawprogram-lk2nd.xml`：只在物理 boot 起点写 `lk2nd.img`。
- `rawprogram-openwrt-boot.xml`：只在物理 boot+512KiB 写 `openwrt-boot.img`。
- `rawprogram-system-sparse.xml`：只写 sparse `system.img`。
- `rawprogram-system-raw.xml`：只写 raw `system.raw.img`；**该镜像需自行从 `system.img` 转换，发布资产不附带它。**

`rawprogram-openwrt-boot.xml` 只用于已经保留 lk2nd 的布局。不要把 OS-only 镜像写到 boot 起点，否则会覆盖 lk2nd。

## 2. 推荐单变量顺序

### D0：验证 lk2nd 本体

从原厂 Android 基线，只使用 `rawprogram-lk2nd.xml` 和 ZIP 内 `lk2nd.img`，不写 system/qhypstub，不改 GPT。

启动后记录：

```bash
fastboot devices
fastboot getvar all
fastboot oem help
adb devices -l
```

同时记录 USB VID:PID。原厂 aboot 与 lk2nd 都可能使用 `18d1:d00d`，所以必须结合命令能力判断，不能只看端口名称。

- 没有 fastboot：停止，先查 lk2nd 本体/设备兼容性，不做 system 实验。
- 有 fastboot：可尝试官方支持的 `fastboot boot openwrt-boot.img` 做不写 OS 的交接测试；fastboot 消失本身不等于 Linux 成功。

### D1：验证合并 boot 布局

需要测试物理合并镜像时，只使用 ZIP 的 `boot.img`，并确保 lk2nd 与 OS boot 的输入来自同一 release。OS boot 必须位于物理 boot+512KiB；不要把合并 `boot.img` 用于 lk2nd `fastboot flash boot`。

### A：原始 sparse system

使用 `rawprogram-system-sparse.xml` 和 `system.img`。首次启动会执行根文件系统扩容并自动重启；ADB/RNDIS 在较晚的 `S90gc` 阶段才配置，需继续观察第二次启动。

可能的外部证据：

- fastboot `18d1:d00d`：只说明 bootloader，不说明 OpenWrt 已启动。
- OpenWrt gadget `18d1:d001`、RNDIS、`adb devices`：说明 gadget 用户空间已运行；用 `adb shell` 继续确认系统身份。
- 开放 SSID `ImmortalWrt`：Wi-Fi 驱动和固件正常时是独立用户空间证据；没有 SSID 不能单独证明未启动。
- RNDIS 网卡出现后，检查 DHCP，并尝试 ping/SSH/HTTP `192.168.1.1`。

ADB 可用时：

```bash
adb shell 'cat /etc/openwrt_release'
adb shell 'cat /proc/cmdline'
adb shell 'cat /proc/partitions'
adb shell 'mount'
```

预期 CMDLINE 包含 `root=/dev/mmcblk0p23`。

### B：仅隔离 sparse/Firehose 兼容性

仅当 A 的刷机工具明确报 sparse/metadata 错误，或 A/B 需要排查容器兼容性时：

```bash
simg2img system.img system.raw.img
```

然后使用 `rawprogram-system-raw.xml`。不要同时执行 `e2fsck -fy`、改 DTS、改 boot 或改 GPT，否则无法知道哪个变量起效。

sparse→raw 不是已确认修复，也不会自动修复 ext4 元数据。只有日志明确指向 ext4 错误时，才另设单独变量检查文件系统。

## 3. 失败后的只读回读

**在恢复 Android 之前**，用已验证可用的 9008 工具只读备份 boot、GPT 和 system，记录文件 SHA256；不要先恢复再分析。

- boot 回读：核对 lk2nd、508–512KiB qhypstub 槽、+512KiB OS boot 是否与实际 release 一致。
- system 回读：检查 p23 是否出现首次启动生成的 `/etc/config/network`、`/etc/config/wireless`，以及根文件系统是否已扩容到分区容量。

这些变化可证明 rootfs 曾挂载并写入。如果 rootfs 已运行但 USB/Wi-Fi 不可用，应转查 `gc/adbd/RNDIS` 和驱动，而不是盲目重编 system。

## 4. 验证边界

CI 会校验发布镜像的 GPT 映射、Android boot 头、DTB、eMMC 静态属性、sparse 几何和 ext4 superblock。静态通过不证明：

- 实际刷写落点和写入内容正确；
- lk2nd/qhypstub 能在本机完成交接；
- Linux、eMMC、rootfs、USB gadget、Wi-Fi 能正常运行。

实机结论必须来自上述外部证据、回读内容或 UART 日志。
