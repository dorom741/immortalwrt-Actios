# JZ07U_V10：p22 自动引导与 9008 诊断

每轮只换一个变量。以同一构建的 `boot.img`、`system.img` 作对照，记录刷机工具／programmer 版本、SHA256 和 UART 日志。正式 `rawprogram.xml` 只写 eMMC 用户区 p22/p23。

## 已有证据

| 对照 | 已确认 | 尚待确认 |
|---|---|---|
| 28 日 RPM p4 | 内置 `run fastboot`；RAM 引导日志已到 Linux 并挂载 p23 | p22 的实际内容不由 RAM 启动结果证明 |
| 29 日旧自动引导 p4 | 从 `0x60c60` 只读 `0x2834` 扇区（5,269,504 B）；日志镜像 5,308,416 B，second DTB 在 `0x503800`，读取窗口截断 DTB | 不能据此判断 9008 是否正确写入 p23 |
| 29 日 p4 v2 | 同 LBA 读 `0x8000` 扇区（16 MiB）；签名对照件 SHA256 `3b945c0cba01f97483c41b9b10e09e03e00356b4486e9518174baff69a82c02a` | 从已正确写入的 p22 自动引导 |

`Error: header_version must be >= 2 to get dtb` 后若继续出现 `second address`、加载 DTB 和 `Starting kernel`，Android v0 的 second 交接已发生。

## 先验证写入，再验证启动

1. 在写入后、设备首次启动前，从用户区回读 p22（LBA `396384`、`32768` 扇区）和 p23（LBA `429152`、`1638400` 扇区），保留原始文件。只对 p22 与 `boot.img` 等长的有效前缀计算 SHA256。
2. p23 应是已展开的 ext4：偏移 `0x438` 的小端魔数为 `0xEF53`，超级块容量为 838,860,800 B。按 sparse chunk 的展开偏移比对 RAW/FILL；`DONT_CARE` 不逐字节比对。如果回读前缀等于 sparse 头及 chunk 数据而没有预期的 ext4 超级块，工具写入了容器。需要检查文件系统时，在副本上运行 `e2fsck -fn`。已经启动过的分区可能有正常写入，须标记回读时机。
3. 固定已知可挂载的 p23：先在 28 日 RPM p4 下 `fastboot boot boot.img`；再从 U-Boot 串口运行 `mmc dev 0 0`、`mmc read ${loadaddr} 0x60c60 0x8000`、`bootm ${loadaddr}`。两条路径均进 Linux 后，仅替换为 p4 v2，记录 `count 32768 … OK`、`Starting kernel` 与 p23 挂载。
4. 若只在 9008 sparse 路线复现，PC 上用 `simg2img system.img system.raw.img` 转为 800 MiB，使用独立的 `rawprogram-system-raw.xml`（`sparse="false"`）只写 p23，再回读。`rawprogram-system-sparse.xml` 则只写原始 sparse `system.img`，适合做同一变量的对照。保持 p4、p22 和 GPT 不变。

## 从第一处失败定位

- p22 回读不一致：检查工具、XML 和分区写入。
- RAM 可启动、同一镜像从 eMMC 未交接：检查 U-Boot 的设备选择、读取窗口和 UART。
- 已进入 Linux、根分区未挂载：检查 p23 读回和 ext4 日志。
- 已挂载、未出现 RNDIS/ADB：检查是否重启、`jz07uv10-rndis-gadget` 与 FunctionFS 日志。旧构建可能因 `rootfs-resizer` 多重启一次；800 MiB 产线应移除该依赖。
- RNDIS/ADB 已出现：通过 `adb shell 'cat /proc/cmdline; mount; date -u'` 确认实际系统；管理地址默认 `192.168.41.1`。无线 PHY 和蜂窝数据面分别验收。

## 电源阶段验收

在已验证 p4 v2 的基础上，记录 p4 红闪、30 秒取消／超时、p22 绿闪、system 绿常亮 30 秒、短按复亮和再次灭灯。另测 UART 中止、手动 fastboot、读盘失败回退及按键跨内核交接。写盘期间的长按应让当前写命令完成并返回应答，之后才请求关机。Boot ROM/SBL 和 Linux 输入驱动初始化前的完整按下／释放可能不可见。

在电池和持续 USB 供电下，分别核对关机与正常重启。当前 BL31 的 `SYSTEM_OFF` 和复位共用 PS_HOLD；若 U-Boot 关机实际重启，单独诊断 PM8916／PSCI。Linux 应通过 `/sbin/poweroff` 有序退出，之后检查 ext4，并确认 USB 管理通道在只灭灯时持续可用。
