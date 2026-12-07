# JZ07U_V10 三卡拓扑与核对步骤

## 1. 拓扑

| slot | role | 物理位置 | 基带控制器 | 射频 |
|---|---|---|---|---|
| 0 | radio | 物理 SIM 卡槽 | uim0 | DSDA 主用卡，发射频驻网 |
| 1 | radio | 已焊芯片的 eSIM 卡位 | uim1 | DSDA 第二卡，发射频驻网 |
| 2 | ro | 第二 eSIM 卡位（未焊） | uim2 | data-only，只读不发射频 |

## 2. 基带 UIM 能力（实测证据）

NON-HLOS 基带含 4 路 UIM 控制器（modem.b21）：

    uim1_{clk,data,reset,present,enable,activity}
    uim2_{clk,data,reset,present,enable,activity}
    uim3_{clk,data,reset,present,enable,activity}
    /pmic/client/uim{1,2,3}_enable

支持 DSDA / DSDS（modem.b05）：`TFW_MULTI_SIM_MODE_DSDA`、`TFW_MULTI_SIM_MODE_DSDS`，
以及 `Switching Single Sim to DSDA`（modem.b27）与第二射频链 `RFM_DEVICE_2`。

NV 可配置激活 slot 数：`/nv/item_files/modem/uim/uimdrv/nv_active_slot_configuration`。

## 3. QMI UIM 接口

基带暴露 QMI UIM 服务（modem.b20 `uimqmi_task.c` / `uimqmi_init`；
modem.b27 `qmi_uim.c`）。经 QMI UIM 可读卡、查 slot 状态、发 APDU。

QMI 服务与 slot 的对应：`QMI UIM` 服务本身不区分 slot，
slot 由 APDU 中的文件路径（EF 选择）决定。**核对方法见 §4。**

## 4. 核对步骤（实机执行）

```bash
# 4.1 基带识别到几个 UIM slot
adb shell su -c 'ls -l /dev/wwan* /dev/sdio*'

# 4.2 每个 slot 的卡状态（基带 UIM 的 present/reset）
adb shell su -c 'cat /sys/class/*uim*/status' 2>&1
adb shell dmesg | grep -iE "uim[0-9]|uicc"

# 4.3 用 AT 命令确认哪个 slot 有卡
#     AT+CPIN? 返回 +CPIN: READY 表示有卡
adb shell su -c 'mmcli -m 0 --command="AT+CPIN?"'

# 4.4 DSDA 是否已启用
adb shell getprop gsm.radio.multisim.config     # 期望 dsda

# 4.5 第三张卡（slot 2）是否 data-only
#     基带 NV: /nv/item_files/modem/uim/uimdrv/nv_active_slot_configuration
```

**⚠️ slot 号 ≠ ModemManager 的 modem index。**
ModemManager 每个 modem 对应一个 QMI 设备，而一个基带 UIM slot 可承载多个
subscription。配错 slot 会导致「卡 1 读到卡 2 的数据」。
核对时以 `dmesg` 里基带打印的 slot 号（`uimN` / `uicc slot 0xN`）为准，
而不是 ModemManager 的列表顺序。

## 5. 第三张卡：基带第三路 UIM（data-only）

### 5.1 原方案：AP 侧 SPI 直读 —— 已放弃

原计划让第三张卡由 AP 通过 SPI 直读（不占射频）。**该方案已放弃**，理由：

| 驱动来源查证 | 结果 |
|---|---|
| 6.18 主线内核树 | 无 `qcom_qc_spi`（5.x 起上游移除） |
| 原厂安卓 kernel（从 boot.img 提取，14MB vmlinux） | **无任何 SIM/UIM 驱动**，唯一的 uicc 字符串是 USB UICC（读卡器模式） |
| `lkiuyu/qcom-firmware` 仓库 | 只有基带固件（modem.bin / nv.bin），无驱动源码 |

**从设备端提取驱动不可行** —— 原厂 kernel 里根本不存在该驱动。

### 5.2 关键发现：原厂安卓也从不直连 SIM

`/vendor/lib/mmi_sim.so` 的字符串证据：

    "SIM config: num=%d. path=%s"
    "SIM%d status" / "SIM0_DETECTED" / "SIM1_DETECTED"
    "sim module: wait qmi_simple_ril_test  finished"
    "_Z15exe_sim_commandv"          ← exe_sim_command()

→ 安卓的 SIM 访问**全部经基带**（`qmi_simple_ril_test` / QMI RIL）。

原厂 fstab 里的

    /devices/soc.0/78b7000.spi/spi_master/spi0/spi0.0  /storage/uicc0

**不是 AP 直驱的 SIM 设备节点**，而是基带 RFS（卡文件系统）挂上来的卡内
文件 —— vold 通过基带拉取卡的 FAT 目录并挂载。

**结论：本机型从设计上就由基带独占 SIM 通路。** AP 侧直读不是「补个驱动」
那么简单，而是要重做整条通路。

### 5.3 实际方案：第三张卡走基带 UIM slot 2，配置为 data-only

基带有 4 路 UIM 控制器（§2），且 NV 可配置激活 slot 数。
**「只读不发射」是基带配置层面的限制，不是硬件限制** —— 把 slot 2 配成
data-only 即可。

最终语义：

| slot | 角色 | 基带控制器 | 射频行为 |
|---|---|---|---|
| 0 | radio | uim0 | 发射，驻网（DSDA 主用） |
| 1 | radio | uim1 | 发射，驻网（DSDA 第二） |
| 2 | ro | uim2 | **data-only，不发射**（短信/数据，不占射频） |

### 5.4 待实机验证

⚠️ 本方案依赖基带侧的多 slot 配置能力，**必须在实机上验证**：

1. 基带能否激活 3 个 UIM slot（`nv_active_slot_configuration` 配 3）
2. slot 2 能否配成 data-only 且不影响 slot 0/1 的 DSDA
3. slot 2 是否仍能收发短信（若需要）

若第 1、2 条不成立，则第三张卡无法实现 —— 届时拓扑退化为 slot 0 + slot 1
两卡 DSDA，这是本机能达到的上限。
