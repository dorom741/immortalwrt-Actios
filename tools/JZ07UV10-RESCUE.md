# JZ07U_V10 initramfs 救援镜像（开发阶段）

此档案只用于生成一个由 U-Boot `fastboot boot` 临时启动的 initramfs 镜像。它不写 `p4`、GPT/MBR、`p22` 或 `p23`；当前不可把它当作已实机验证的恢复方案。

## 构建

在 GitHub Actions 的 `Build_高通410系列` 工作流中选择 `jz07uv10-rescue`。救援 profile 不安装任何 feed，也不引入自定义 feed 包，只使用 OpenWrt 核心包定义；这可避免 feed 的默认包和伪包选项通过 Kconfig `select` 重新引入无关依赖。工作流仍以 `jz07uv10.config` 为基础并执行两阶段 Kconfig 处理：第一次 `make defconfig` 展开核心包默认值，救援裁剪器关闭其余包，第二次 `make defconfig` 只恢复救援白名单的传递依赖。initramfs 使用内嵌 gzip 压缩，并启用 USB configfs/RNDIS 与救援启动参数。成功后下载 `JZ07U_V10_initramfs_rescue*` artifact。

生成文件：

- `jz07uv10-initramfs-rescue-boot.img`：Android boot header v0，FDT 放入 second 区，cmdline 不含 p23 root；最终大小必须严格小于 U-Boot 的 32 MiB `fastboot boot` 下载上限。
- `BUILD-MANIFEST.txt`：原始/压缩 initramfs、压缩内核、DTB、Android boot 镜像各部分大小及下载余量。
- `SHA256SUMS`：镜像校验值。

只有打包步骤成功时才会发布正式 `JZ07U_V10_initramfs_rescue*` artifact；失败时仅发布带 `-diagnostic-failed` 后缀的诊断 artifact，避免下游把失败产物误认为可刷写镜像。

裁剪后的 rootfs 采用经审查的精确 38 包核心依赖闭包，保留 busybox/procd、`ip-tiny`/UCI、RNDIS、watchdog、uhttpd、mbedTLS/ustream 与 rpcd/ubus 基础组件，不包含完整 LuCI、代理插件、基带/WCNSS 固件、SSH、ADB、opkg 或常规防火墙/DNS 套件。CI 会在裁剪前拒绝已安装 feed 的救援构建；第二次 `make defconfig` 后若实际包集与允许闭包不完全一致，也会直接失败。mbedTLS provider 用于满足 uhttpd 的构建及运行依赖；当前 uhttpd 仍会在救援启动早期被显式禁用，Web Failsafe 尚未实现，因此不能宣称已提供可用的 HTTP/HTTPS 恢复界面。

## 远端 USB 观察

救援启动参数包含 `jz07uv10_rescue=1`。早期 init 脚本会用 configfs 建立 RNDIS gadget，并给设备端 `usb0` 配置 `192.168.77.1/24`。主机侧需将新出现的 RNDIS 网卡手动设置为 `192.168.77.2/24`。

脚本设置的 USB ID 是 `18d1:d001`，但它只用于区分本次开发镜像，**尚未在 JZ07U 实机验证**。当前实现不启动未配置凭据的 SSH/ADB/Web 服务；因此本阶段验收只到 USB RNDIS 枚举与 link carrier，不代表已具备远程 shell 或网页刷机能力。

## Fastboot 复位原因诊断

与本次救援代码配套的新 U-Boot 增加了只读命令 `jz07uv10_diag`。设备回到 U-Boot fastboot 后可执行：

```sh
fastboot oem run "jz07uv10_diag"
```

输出包含 PM8916 PON 的 `POFF_REASON1/2` 原始值及 `pmic_watchdog_reset=0/1`。该命令只读寄存器，不写分区；它能确认是否为 PM8916 watchdog 复位，**不能还原触发 watchdog 前的内核错误/堆栈**。构建产物 `tmp/jz07uv10/u-boot-test-signed/u-boot-jz07uv10-oemrun-diag-pmic-msm8916-v3.mbn`（877,424 B，SHA256 `c9c48430f8f005390c3a1a5333f151248dc2776d9e55127099c5c5543df10d9b`）已在 Docker 内构建并用 MSM8916 v3 格式签名，尚未刷机验证；设备当前 U-Boot 不会自动具有此命令。

## Watchdog 边界

救援 initramfs 的早期服务会打开 PM8916 `/dev/watchdog0`。RNDIS host carrier 建立且 gadget 仍绑定时，每 5 秒喂狗；未建立 carrier 时不喂狗，设备树配置的 60 秒超时预期触发 PMIC hard reset。重启后 U-Boot 默认进入 fastboot 是**待实机验证**的链路。

该机制从 Linux 用户空间服务启动后才开始，不覆盖 U-Boot 跳转到 Linux、内核早期初始化或 PMIC watchdog 驱动 probe 之前的卡死。故 watchdog reset → U-Boot fastboot 尚未实测闭环前，禁止无人值守执行完整 `bootm` / `bootm go`。

## 单次验收建议

1. 确认设备仍在已知可用的 `18d1:d00d` U-Boot fastboot，并保存本机当前 p4/p22 备份及镜像 SHA256。
2. 先用主机 USB 可观察的 `fastboot boot jz07uv10-initramfs-rescue-boot.img` 做一次人工看护测试；不要 `fastboot flash`。
3. 观察是否出现 RNDIS USB 设备、网卡及 carrier；随后主机设置 `192.168.77.2/24`。
4. 仅在有 UART 或等价远端观测手段时，单独验证“停止喂狗 → PMIC reset → U-Boot fastboot 重新枚举”。不要与改镜像、改内核参数或写分区混在同一轮实验中。
5. 只有上述闭环通过后，再评估加入经认证的 SSH/Web Failsafe 服务和正式系统切换。
