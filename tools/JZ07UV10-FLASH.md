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
