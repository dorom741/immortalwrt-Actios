#!/bin/bash
# DIY脚本
# https://github.com/P3TERX/Actions-OpenWrt
# 文件名: diy-part2.sh
# 功能说明: OpenWrt DIY脚本第2部分（更新feeds之后）
# 版权: (c) 2019-2024 P3TERX <https://p3terx.com>
# 基于 MIT 开源协议，详见 /LICENSE

# 修改默认IP地址
#sed -i 's/192.168.1.1/192.168.100.1/g' package/base-files/files/bin/config_generate


# 修改默认主题为 argon（路径不存在时跳过，不中断编译）
sed -i 's/luci-theme-bootstrap/luci-theme-argon/g' feeds/luci/collections/luci/Makefile 2>/dev/null || true

# 启用 IPv4 策略路由（直接写入内核 platform config，绕过 make defconfig 的依赖检查）
# CONFIG_KERNEL_IP_ADVANCED_ROUTER 在 OpenWrt Config.in 中无对应 wrapper，必须用此方式
#for cfg in target/linux/msm89xx/config-*; do
#  grep -q 'CONFIG_IP_ADVANCED_ROUTER' "$cfg" || echo 'CONFIG_IP_ADVANCED_ROUTER=y' >> "$cfg"
#  grep -q 'CONFIG_IP_MULTIPLE_TABLES' "$cfg" || echo 'CONFIG_IP_MULTIPLE_TABLES=y' >> "$cfg"
#done


# 临时添加的插件
# git clone https://github.com/lkiuyu/luci-app-cpu-perf package/luci-app-cpu-perf
# git clone https://github.com/lkiuyu/luci-app-cpu-status package/luci-app-cpu-status
# git clone https://github.com/gSpotx2f/luci-app-cpu-status-mini package/luci-app-cpu-status-mini
# git clone https://github.com/lkiuyu/luci-app-temp-status package/luci-app-temp-status
# git clone https://github.com/lkiuyu/DbusSmsForwardCPlus package/DbusSmsForwardCPlus

# 添加 Liquid LuCI 主题；固定版本并与 Argon 共存
git clone --depth=1 --branch luci-theme-liquid-v1.0-r22 https://github.com/zzsj0928/luci-theme-liquid.git package/luci-theme-liquid
patch -d package/luci-theme-liquid -p1 < "$GITHUB_WORKSPACE/patches/luci-theme-liquid-preserve-selection.patch"

# 兼容旧核心源码：libffi 已从 packages feed 迁入核心仓库；无原生定义时补齐
# 来源：openwrt/openwrt 9b835ec6264f3364a22a9c67909f16bf5e5328d1
if [ ! -f package/libs/libffi/Makefile ]; then
  LIBFFI_OVERLAY="$GITHUB_WORKSPACE/package-overlay/libs/libffi/Makefile"
  if [ ! -f "$LIBFFI_OVERLAY" ]; then
    echo "错误：缺少 libffi 包定义：$LIBFFI_OVERLAY" >&2
    exit 1
  fi
  mkdir -p package/libs/libffi || exit 1
  cp "$LIBFFI_OVERLAY" package/libs/libffi/Makefile || exit 1
fi

# 添加 JZ07U_V10 设备支持（DTS + device profile）
# 注入失败必须中断脚本：否则 patch 上下文漂移时 profile 不会被写入，
# make defconfig 会静默把 DEVICE_openstick-jz07uv10 裁掉，CI 却"成功"产出
# 默认机型（ufi003）的固件 —— 那是一份没有基带、也不是本机型号的固件。
set -e
cp "$GITHUB_WORKSPACE/dts/msm8916-thwc-jz07uv10.dts" target/linux/msm89xx/dts/
patch -p1 < "$GITHUB_WORKSPACE/patches/msm89xx-add-jz07uv10-device.patch"
grep -q 'openstick-jz07uv10' target/linux/msm89xx/image/msm8916.mk || {
	echo "错误：JZ07U_V10 profile 注入失败（patch 未生效）" >&2
	exit 1
}

# JZ07U_V10 专用基带固件包（基带取自本机原厂 NON-HLOS 备份）
mkdir -p package/firmware/qcom-firmware-jz07uv10
cp -r "$GITHUB_WORKSPACE/package-overlay/firmware/qcom-firmware-jz07uv10/." package/firmware/qcom-firmware-jz07uv10/

# 打开 PM8916 电池/充电驱动（内核 6.18 已含驱动本体，只是 config 没开）
patch -p1 < "$GITHUB_WORKSPACE/patches/msm89xx-enable-pm8916-power-drivers.patch"
grep -q 'CONFIG_BATTERY_PM8916_BMS_VM=y' target/linux/msm89xx/config-6.18 || {
	echo "错误：PM8916 电源驱动 patch 未生效" >&2
	exit 1
}

