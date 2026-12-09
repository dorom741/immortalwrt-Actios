# JZ07U_V10 电源管理能力边界

## 1. 硬件事实

本机**是电池机**（不是纯 USB 供电）。

- 充电 IC：PM8916 内部集成的 LBC（Linear Battery Charger），
  寄存器 0x1000(chgr) / 0x1200(bat_if) / 0x1300(usb) / 0x1600(misc)。
  **原厂 DTB 里没有 smb1351/smb1360 设备节点** —— 只有一个孤儿 pinctrl
  `smb_int_pin`（label = "smb1360_int_gpio"），无 phandle、无引用。
- BMS：PM8916 的 VM-BMS，寄存器 0x4000。无独立 fuel gauge IC。
- 电池：1500 mAh（`qcom,fcc-mah = <0x5dc>`，安卓 VM_BMS 读到 fcc_mah=1472），
  内阻 210 mΩ（实测 235 mΩ），识别电阻 75 kΩ（`qcom,batt-id-kohm`），
  满充 4.20 V，放电截止 3.40 V。

安卓日志实证（`android_boot_log/4.log`）：

    D/VM_BMS(435): For batt_temp=228 fcc_mah=1472
    D/VM_BMS(435): For ocv=4155000 batt_temp=228 soc=99
    D/VM_BMS(435): power_supply_update: ocv_uv=4158183 ibatt=-106538 soc=99

## 2. 9008 为什么不需要电池

电池是 PMIC 的主供电路径：USB 5V → LBC → 电池 → PM8916 各路 LDO/SMPS。
EDL 阶段 bootloader 走 USB VBUS 直供，绕过 LBC/BMS 路径，因此无电池可进 EDL；
缺电池时 VBAT 轨无法维持，AP 无法正常启动。

**推论：电池老化/损坏是「能进 EDL、不能进系统」的常见根因。**

## 3. Linux 侧能力边界（重要）

主线 `pm8916_bms_vm.c` **只导出电压**：

    bat->vbat_now = vbat_data[PM8916_BMS_VM_FIFO_COUNT - 1] * 300;   /* 300 µV/LSB */

注册属性为 `POWER_SUPPLY_PROP_VOLTAGE_NOW` 等，**没有** `capacity`、
`current_now`、`energy_now`、`temp`。

**所以在 OpenWrt 上能拿到的是 `voltage_now`，拿不到 SOC（电量百分比）。**
SOC 由安卓侧 `/system/bin/vm_bms` 用户态守护进程按 OCV 曲线计算，
主线没有对应实现。

如需 SOC，需自行按原厂 `qcom,palladium-batterydata` 里的
`qcom,fcc-temp-lut`（OCV-温度查表）实现，或移植 VM_BMS 算法。
**本计划不包含 SOC 实现。**

### VADC 电池通道的能力边界

板级 DTS 在共享 `pm8916.dtsi` 的 7 个通用 VADC 通道之后，补了 4 个电池相关通道
（`channel@6` vbat_sns / `channel@b` chg_temp / `channel@30` batt_therm /
`channel@31` batt_id）。除 `reg` 外，只给原厂明确标为 ratiometric 的
`channel@30` / `channel@31` 写了 `qcom,ratiometric`，其它属性不照搬。

- 主线 `qcom-spmi-vadc` 驱动的 `scale_fn_type` 由**驱动内部的通道表**
  （`vadc_chans[]`）决定，设备树写不了；
- 原厂下游 DTB 里的 `scale-function` 在主线根本不是 DT 属性；
- 原厂 `qcom,hw-settle-time = <0x0b>`（11）按主线的 DT 语义（单位微秒）
  是**非法值**（要求 `<=1000 且 %100==0` 或 `>1000 且 %2000==0`），
  照抄会让驱动 probe 直接失败；
- 原厂的 `pre-div-channel-scaling = <0x01>` 是高通私有属性且语义是**索引**，
  主线对应属性 `qcom,pre-scaling` 的语义是**值对**，直接照搬会得到错误的分压比。
- 原厂 `chan@30` / `chan@31` 的 `qcom,calibration-type = "ratiometric"`
  与主线 `qcom,ratiometric` 是同一语义：它选择 ratiometric 校准图，
  **不是一组需要实测猜出的校准参数**，因此可以按原厂值补写。

因此这 4 个通道在主线上的实际能力是：

| 通道 | `reg` | 驱动通道表类型 | 实际可用读数 |
|---|---|---|---|
| vbat_sns | `0x06` (`VADC_VBAT_SNS`) | `VADC_CHAN_NO_SCALE` | **只有原始 ADC 码**，没有标定后的电压 |
| chg_temp | `0x0b` (`VADC_CHG_TEMP`) | `VADC_CHAN_NO_SCALE` | **只有原始 ADC 码**，没有标定后的温度 |
| batt_therm | `0x30` (`VADC_LR_MUX1_BAT_THERM`) | `VADC_CHAN_NO_SCALE` | **只有原始 ADC 码**，没有标定后的温度 |
| batt_id | `0x31` (`VADC_LR_MUX2_BAT_ID`) | `VADC_CHAN_VOLT` + `SCALE_DEFAULT` | **RAW + PROCESSED**（驱动默认缩放；未与原厂读数标定比对） |

结论：**batt_therm / chg_temp 的温度换算与 batt_id 的电阻换算未经实机标定。**
`ratiometric` 只修正校准类型选择，不代表已经验证读数与原厂一致；
其余校准或缩放属性仍需实机与原厂读数比对后才能补写。

## 4. 充电安全阈值

| 属性 | 值 | 单位 |
|---|---|---|
| `qcom,fast-charge-safe-voltage` | 4200000 | uV（4.20 V） |
| `qcom,fast-charge-safe-current` | 1440000 | uA（1440 mA） |

原厂 dtb2 的对应值：`qcom,vddmax-mv = <0x1068>`（4200 mV）、
`qcom,ibatsafe-ma = <0x5a0>`（1440 mA）。

⚠️ 属性单位是 uV/uA，不是 mV/mA。写错会导致充电电压/电流退到驱动最小值。

## 5. 验证

```bash
# 电池电压（µV）
cat /sys/class/power_supply/battery/voltage_now
cat /sys/class/power_supply/battery/status
# VADC 通道（sysfs 编号 = 通道的 reg 值）
ls /sys/bus/iio/devices/                      # 先确认设备号（通常 iio:device0）
cat /sys/bus/iio/devices/iio:device0/in_voltage6_raw    # vbat_sns   (reg 0x06)
cat /sys/bus/iio/devices/iio:device0/in_voltage11_raw   # chg_temp   (reg 0x0b)
cat /sys/bus/iio/devices/iio:device0/in_voltage48_raw   # batt_therm (reg 0x30)
cat /sys/bus/iio/devices/iio:device0/in_voltage49_raw   # batt_id    (reg 0x31)
cat /sys/bus/iio/devices/iio:device0/in_voltage49_processed  # batt_id 默认缩放电压（未标定）
dmesg | grep -iE "pm8916|bms|charger|power_supply|vadc"
```

> **为什么是 6/11/48/49**：
> `qcom-spmi-vadc.c` 的 `vadc_get_fw_data()` 把 DT 子节点的 `reg`
> 写入 `iio_chan->channel`（0x06、0x0b、0x30、0x31 的十进制分别为
> 6、11、48、49）。`industrialio-core.c` 命名单端通道的 sysfs 文件时
> 使用的是 **`chan->channel`**，所以文件名是
> `in_voltage6_raw` / `in_voltage11_raw` / `in_voltage48_raw` /
> `in_voltage49_raw`。
>
> `iio_chan->address = index++` 是驱动内部查表的地址，
> **不是 sysfs 文件编号**；不要用它推导 `in_voltage7/8/9/10_raw`。

## 6. 本次未验证的事项

- VADC 这 4 个通道的**实际读数** —— 无实机，未在设备上读过 `in_voltage*_raw`。
- **batt_therm / batt_id 的标定** —— 无实机与原厂读数的比对，
  当前温度/电阻换算**未经实机标定**。
- 充电是否真能到 **4.20 V / 1440 mA** —— 无实机验证，
  只核对了设备树属性值与单位。
- **SOC** —— **不在本项目范围内**；需要移植 VM_BMS 算法（或自行按
  OCV-温度查表实现）后才能提供电量百分比。
