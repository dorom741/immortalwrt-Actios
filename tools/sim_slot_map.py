#!/usr/bin/env python3
"""JZ07U_V10 三卡拓扑映射。

约定：
  slot   基带 UIM slot 号（0 起）。本机 NON-HLOS 基带实测有 4 路 UIM
        控制器（uim0/uim1/uim2/uim3，见 modem.b21 的 uimN_{clk,data,reset,
        present,enable,activity} 信号与 /pmic/client/uimN_enable）。
  role  "radio" = 该卡由基带管理，可参与射频发射
        "ro"    = 该卡只需读取 SIM，不占用射频链路
  path  该卡在 OpenWrt 下的可达路径。基带 UIM 走 QMI UIM 服务。

三张卡全部走基带 UIM：AP 侧直读 SIM 的方案已放弃
（6.18 内核无 QCTF qcom_qc_spi 驱动；原厂安卓 kernel 内也无 SIM 驱动，
证明该机型从设计上就由基带独占 SIM 通路）。详见 README-sim-slots.md。

slot 号与 ModemManager 看到的 modem index 不是一回事：
ModemManager 每个 modem 对应一个 QMI 设备，而一个基带 UIM slot 可以
承载多个 subscription。核对步骤见 README-sim-slots.md。
"""

from typing import Dict, List

# 本机板载拓扑：
#   - 1 个物理 SIM 卡槽
#   - 2 个 eSIM 卡位，其中 1 个已焊芯片
#   基带侧：slot 0 = 物理 SIM 槽，slot 1 = 已焊 eSIM，slot 2 = 未焊 eSIM 位
#   前两张走 DSDA 同时发射驻网；第三张配置为 data-only（不发射）。
_SLOTS: List[Dict] = [
    {
        "slot": 0,
        "role": "radio",
        "path": "/dev/wwan0qmi0",
        "notes": "物理 SIM 卡槽，基带 UIM0，DSDA 主用卡，发射频驻网",
    },
    {
        "slot": 1,
        "role": "radio",
        "path": "/dev/wwan0qmi0",
        "notes": "已焊芯片的 eSIM 卡位，基带 UIM1，DSDA 第二卡，发射频驻网",
    },
    {
        "slot": 2,
        "role": "ro",
        "path": "/dev/wwan0qmi0",
        "notes": "第二 eSIM 卡位（未焊），基带 UIM2，配 data-only 只读不发射频",
    },
]


def slot_map() -> List[Dict]:
    """返回三卡拓扑映射列表。调用方不应修改返回的字典。"""
    return [dict(entry) for entry in _SLOTS]
