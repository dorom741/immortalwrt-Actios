# JZ07U_V10 刷写文件说明（U-Boot 链）

解压 `OpenWrt_jz07uv10_*_刷机包.zip` 一次即可使用。自动引导需要 p4 U-Boot v2
或更新版（从 `0x60c60` 读 `0x8000` 扇区）；p4 独立交付。旧版只读 `0x2834`
扇区，遇到较大的镜像会截断 second 区。这个刷机包只写 p22 和 p23。

| 文件 | 刷到哪 | 说明 |
|---|---|---|
| `boot.img` | **p22 (boot)** | **U-Boot 链唯一正确的 boot 镜像**：Android v0，内核 gzip 压缩，DTB 在 second 区。CI 已逐项校验（`verify_jz07uv10_images.py --boot`） |
| `system.img` | p23 (system) | Android sparse，展开为 800 MiB ext4 |
| `rawprogram.xml` | 9008 线刷 | 写 eMMC 用户区 p22 与 p23；无 GPT 或 patch 条目 |

`openwrt-boot.img` 是转换用的 appended-DTB 输入。`boot-lk2nd.img` 和独立 `lk2nd.img`
属于旧引导链。这三者不在正式包内；U-Boot 引导使用这里的 `boot.img`。

## 快速刷写（fastboot，p4 为 U-Boot 时）

刷写前核对包内 `SHA256SUMS`，确认 `boot.img`、`system.img` 的内容与产线一致。
Windows 可运行 `刷入JZ07U_V10.bat`。脚本先核对唯一设备、机型、两个分区容量及设备的
`max-download-size`，输入 `FLASH` 后才写盘。有一步失败就结束。随包 fastboot 32.0.0
支持按报告的限制重分 sparse；使用命令行时也应查询该限制，不使用 `-S 200m`。
如果本机的 PowerShell 策略禁止运行 `.ps1`，使用下方的 fastboot 命令即可。

```sh
sha256sum -c SHA256SUMS
fastboot getvar product
fastboot getvar max-download-size
fastboot flash boot boot.img
fastboot flash system system.img
fastboot reboot
```

`fastboot boot boot.img` 可不刷分区直接从内存引导验证。

## 9008 sparse 对照

使用随包 XML 和支持 Android sparse 的刷机工具。首次启动前回读 p22/p23，核对镜像
有效前缀与 ext4 超级块。如果 p23 回读显示工具只写了 sparse 容器，用
`simg2img system.img system.raw.img` 配独立资产 `rawprogram-system-raw.xml`，只重测 p23。
详细判定见构建信息中的 `JZ07UV10-DIAGNOSTICS.md`。

## 常见报错对照

| 串口/主机现象 | 原因 | 处理 |
|---|---|---|
| `FDT and ATAGS support not compiled in` 后复位 | 刷进 p22 的镜像 second 区没有 DTB（例如误刷 `boot-lk2nd.img` 或 `openwrt-boot.img`） | 重刷 `boot.img` |
| `Kernel command line: lk2nd` + `size 332 KiB` | 同上——镜像头是 lk2nd 的 | 同上 |
| `adb devices` 有设备但无网络 | legacy g_ether 的 VID/PID 撞 ADB ID | 2026-12 起的固件已改发 RNDIS（VID 0x18d1 / PID 0xd001），主机侧装 RNDIS 驱动 |
| `opkg update` 报 `SSL verify error: certificate is not yet valid`（wget 返回 5） | 设备时间早于证书生效时间；旧日志曾显示 RTC 从 1970 年启动 | 新固件先以实际构建时间作为下限，联网后由 `sysntpd` 校准。旧固件或更换证书后仍报错时，先校准真实时间。 |

已运行旧固件时，可在时间正确的 Linux/macOS 主机上执行（设备需要可达软件源）：

```sh
adb shell "date -s @$(date +%s) && opkg update"
```

## ADB

设备侧是自动的：`/etc/init.d/jz07uv10-rndis-gadget`（S99）在发布 RNDIS 的同一个
gadget 上追加一个 FunctionFS function，拉起 `adbd`。RNDIS 与 ADB 共用一条 USB
复合设备，**ADB 起不来不影响 RNDIS**（设备照常发 RNDIS，只是没有 ADB）。

`adbd` 通过 FunctionFS v2 提供 WinUSB 和接口 GUID 描述符。Windows 首次连接时应绑定
ADB 子接口；在未装过旧驱动的主机上用 `adb devices -l` 验收绑定结果。

Linux 主机不需要装驱动（内核 `rndis_host`/`usbfs` 已内建）。

设备上手动验证（不重启，直接补一次发布）：

```sh
G=/sys/kernel/config/usb_gadget/jz07uv10
mkdir -p /dev/usb-ffs/adb
mount -t functionfs adb /dev/usb-ffs/adb
mkdir -p $G/functions/ffs.adb
ln -s $G/functions/ffs.adb $G/configs/c.1/ffs.adb
/usr/bin/adbd -D &
sleep 2
UDC=$(cat $G/UDC); echo "" > $G/UDC; echo "$UDC" > $G/UDC   # 重新枚举
/usr/bin/verify_jz07uv10_rndis.sh
```

验收脚本会额外检查三项：`functionfs` 已挂载、`ffs.adb` 已链入配置、`adbd` 在跑。

## 网络

默认管理地址是 `192.168.41.1/24`（如构建时显式用了 `__ip__`，以该次构建说明为准）。
访问 `/` 进入 LuCI Argon，指南在 `/guide.html`；root 登录默认 GNU Bash。
`br-lan` 保留 `usb0`；LAN DHCPv4 不下发默认网关和 DNS，主机可继续使用原有网络。

注意：这条规则对 `br-lan` 的所有客户端生效，**WiFi 客户端同样拿不到网关**。
要恢复 WiFi 共享上网，可删除两条选项并提交：

```sh
uci del_list dhcp.lan.dhcp_option '3'
uci del_list dhcp.lan.dhcp_option '6'
uci commit dhcp
/etc/init.d/dnsmasq restart
```

恢复旧备份后，如果 `dhcp.lan.dhcp_option` 仍是旧式 `3` / `6` 标量且没有自定义
DHCP 选项，可重新建立这两条列表：

```sh
uci -q delete dhcp.lan.dhcp_option
uci add_list dhcp.lan.dhcp_option '3'
uci add_list dhcp.lan.dhcp_option '6'
uci commit dhcp
/etc/init.d/dnsmasq restart
```

## 升级

这台机器只有 512 MiB 内存，**整镜像 sysupgrade 走不通**（800 MiB 的 rootfs
装不进 /tmp）。升级由主机侧工具 `tools/jz07uv10_upgrade.py` 完成，三步：

```sh
# 1. 备份配置（uci 设置，/etc/config）
python3 tools/jz07uv10_upgrade.py backup --host 192.168.41.1 --out backup.tar.gz

# 2. 刷分区（boot.img 刷前会被 verify_jz07uv10_images.py --boot-only 校验）
python3 tools/jz07uv10_upgrade.py flash --boot boot.img --system system.img
fastboot reboot

# 3. 恢复配置
python3 tools/jz07uv10_upgrade.py restore --host 192.168.41.1 --archive backup.tar.gz
```

只换 rootfs 就只传 `--system`；只换内核就只传 `--boot`。任一步失败立即停止，
不会继续刷第二个分区。

**保什么、丢什么**：配置（uci 设置）备份后能恢复；opkg 后装的包**会丢**
（rootfs 被镜像整体替换），需要的话重新 `opkg install`。

p22 是 U-Boot 引导的分区，运行中也能热刷（不需要 fastboot），刷前先校验：

```sh
python3 tools/verify_jz07uv10_images.py --boot-only --boot boot.img
dd if=boot.img of=/dev/mmcblk0p22 conv=fsync
```

如果 fastboot 不能分块写入，先核对 `max-download-size` 与客户端版本，再重试同一份
Android sparse 镜像；9008 raw 对照只用于判断对应工具是否正确展开 sparse。
