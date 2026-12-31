# JZ07U_V10 刷写文件说明（U-Boot 链）

本设备的 p4 分区是 U-Boot。U-Boot 引导 p22 的方式是 Android boot image 的
**second 区找 DTB**——second 区没有 DTB 时它会直接复位，串口报
`FDT and ATAGS support not compiled in`。下表告诉你哪个文件刷哪个分区。

| 文件 | 刷到哪 | 说明 |
|---|---|---|
| `boot.img` | **p22 (boot)** | **U-Boot 链唯一正确的 boot 镜像**：Android v0，内核 gzip 压缩，DTB 在 second 区。CI 已逐项校验（`verify_jz07uv10_images.py --boot`） |
| `system.img` | p23 (system) | Android sparse ext4 rootfs |
| `lk2nd.img` | p4（仅 lk2nd 链） | 原生 openstick lk2nd 链的引导器；本项目 p4 已是 U-Boot，**不要刷** |
| `boot-lk2nd.img` | 不要刷 p22 | lk2nd 链三合一物理镜像（lk2nd + qhypstub + OS boot），仅给 p4=lk2nd 的设备/9008 线刷用。U-Boot 会把它的 lk2nd 头当内核解析并复位 |
| `openwrt-boot.img` | 不要刷 p22 | msm89xx 产线原始 OS boot（DTB appended 在内核区尾，second 区为空），U-Boot bootm 拿不到 DTB。它是 `boot.img` 的原料，保留用于诊断 |
| `rawprogram.xml` | 9008 线刷 | 写 p22=boot.img、p23=system.img，不动 GPT |

## 快速刷写（fastboot，p4 为 U-Boot 时）

```sh
fastboot flash boot boot.img
fastboot flash system system.img
fastboot reboot
```

`fastboot boot boot.img` 可不刷分区直接从内存引导验证。

## 常见报错对照

| 串口/主机现象 | 原因 | 处理 |
|---|---|---|
| `FDT and ATAGS support not compiled in` 后复位 | 刷进 p22 的镜像 second 区没有 DTB（例如误刷 `boot-lk2nd.img` 或 `openwrt-boot.img`） | 重刷 `boot.img` |
| `Kernel command line: lk2nd` + `size 332 KiB` | 同上——镜像头是 lk2nd 的 | 同上 |
| `adb devices` 有设备但无网络 | legacy g_ether 的 VID/PID 撞 ADB ID | 2026-12 起的固件已改发 RNDIS（VID 0x18d1 / PID 0xd001），主机侧装 RNDIS 驱动 |
| `opkg update` 报 `SSL verify error: certificate is not yet valid`（wget 返回 5） | 本机无电池 RTC，开机时钟停在 1970，证书尚未生效 | 新固件开机自动把时钟抬到构建时刻，NTP 可用后自动校准；旧固件可先 `date -s @<unix 秒>` 再 `opkg update` |

## ADB

设备侧是自动的：`/etc/init.d/jz07uv10-rndis-gadget`（S99）在发布 RNDIS 的同一个
gadget 上追加一个 FunctionFS function，拉起 `adbd`。RNDIS 与 ADB 共用一条 USB
复合设备，**ADB 起不来不影响 RNDIS**（设备照常发 RNDIS，只是没有 ADB）。

Windows 侧需要一次性装驱动：这份 `adbd` 不带 Microsoft OS 描述符，无法像 RNDIS
那样免驱。用 Zadig 选 `ADB Interface (FF/42/01)` → 装 **WinUSB**，之后
`adb devices` 就能看到设备。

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

固件里的 `br-lan` 是 `192.168.41.1/24`，DHCP **不下发默认网关和 DNS**（PC 接上
USB 后保留自己的网关和 DNS，路由表零变化）。这两个值是**编译期写进镜像**的
（改 `config_generate` 与 dnsmasq 的配置模板），刷完即生效，不需要任何额外操作。

注意：这条规则对 `br-lan` 的所有客户端生效，**WiFi 客户端同样拿不到网关**。
要恢复 WiFi 共享上网，删掉两条 `dhcp_option` 即可（一行 uci，完全可逆）：

```sh
uci del_list dhcp.lan.dhcp_option '3'
uci del_list dhcp.lan.dhcp_option '6'
/etc/init.d/dnsmasq restart
```

存量设备（不刷 p23）手动改网络，跑这几行即可（效果与刷机相同）：

```sh
uci set network.lan.ipaddr='192.168.41.1/24'
uci add_list dhcp.lan.dhcp_option '3'
uci add_list dhcp.lan.dhcp_option '6'
uci commit network
uci commit dhcp
/etc/init.d/network restart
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

若 fastboot 刷 800 MiB 镜像因主机 RAM/USB 带宽失败，先把镜像稀疏化
（`img2simg system.img system.simg`）再刷；产线的 `system.img` 本身已是
Android sparse 格式。
