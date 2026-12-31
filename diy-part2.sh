#!/bin/bash
# 所有注入步骤必须失败即停，避免 CI 在配置或补丁未生效时继续产出错误固件。
set -euo pipefail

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

# 开机时间下限：实机曾从 1970 年启动，导致 opkg update 的 HTTPS 证书
# 被判为尚未生效（wget returned 5）。
# 把构建时刻烙进 files/etc/init.d/jz07uv10-time-floor（START=05，每次开
# 机把时钟抬到不早于构建时刻），sysntpd（默认启用）随后收敛到真实时间。
# 仅完整系统注入；救援与其他机型移除该脚本，保持 rootfs 与上游一致。
if [ "${PROFILE:-}" = "jz07uv10" ] && [ "${JZ07UV10_RESCUE:-0}" != "1" ]; then
  BUILD_EPOCH="$(date +%s)"
  sed -i "s/__JZ07UV10_TIME_FLOOR__/${BUILD_EPOCH}/" files/etc/init.d/jz07uv10-time-floor
  grep -Fq 'date -s @"$TIME_FLOOR"' files/etc/init.d/jz07uv10-time-floor || {
    echo "错误：时间下限脚本缺少 date -s 逻辑" >&2
    exit 1
  }
  if grep -q '__JZ07UV10_TIME_FLOOR__' files/etc/init.d/jz07uv10-time-floor; then
    echo "错误：时间下限占位符未被替换" >&2
    exit 1
  fi
else
  rm -f files/etc/init.d/jz07uv10-time-floor
fi

# 救援 rootfs 只依赖 OpenWrt 核心包；不引入任何 feed 或自定义 feed 包，
# 避免 feed 的默认包/伪包选项（如 LuCI TLS provider）重新选中无关依赖。
if [ "${JZ07UV10_RESCUE:-0}" != "1" ]; then
  # 其他机型保留 Liquid LuCI 主题；JZ07U_V10 完整系统只用 Argon。
  if [ "${PROFILE:-}" != "jz07uv10" ]; then
    git clone --depth=1 --branch luci-theme-liquid-v1.0-r22 https://github.com/zzsj0928/luci-theme-liquid.git package/luci-theme-liquid
    patch -d package/luci-theme-liquid -p1 < "$GITHUB_WORKSPACE/patches/luci-theme-liquid-preserve-selection.patch"
  fi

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

  # JZ07U_V10 专用基带固件包（基带取自本机原厂 NON-HLOS 备份）
  mkdir -p package/firmware/qcom-firmware-jz07uv10
  cp -r "$GITHUB_WORKSPACE/package-overlay/firmware/qcom-firmware-jz07uv10/." package/firmware/qcom-firmware-jz07uv10/

  # ADB 免驱：让 adbd 自己声明 MS OS 描述符，Windows 就能自己认出该给
  # ADB 接口装哪个驱动，不必手工装驱动，也不必把驱动装在复合设备父节点
  # 上（那样 Windows 根本不拆 &MI_xx 子接口，adb.exe 一条都扫不到）。
  #
  # adbd 来自 openstick feed，版本很老（android-tools 4.2.2 / 1.3.2），它
  # 用的是 functionfs 的 v1 描述符格式 —— 那个格式根本没有 MS OS 描述符
  # 的位置。OpenWrt 的标准 patch 机制会应用包目录下的 patches/，所以把
  # 补丁放进去就行，不用改 feed 的 Makefile。
  ADBD_PKG_DIR="package/feeds/openstick/android-tools"
  if [ -d "$ADBD_PKG_DIR" ]; then
    mkdir -p "$ADBD_PKG_DIR/patches"
    cp "$GITHUB_WORKSPACE/patches/android-tools-adbd-ms-os-desc.patch" \
      "$ADBD_PKG_DIR/patches/"
  else
    echo "错误：找不到 adbd 包目录 $ADBD_PKG_DIR" >&2
    exit 1
  fi

  # 校验外部传入的自定义管理 IP（严格 IPv4），避免污染 config_generate 或命令注入。
  validate_ipv4() {
    python3 - "$1" <<'PY'
import ipaddress, sys
ip = sys.argv[1]
addr = ipaddress.IPv4Address(ip)
assert str(addr) == ip
PY
  }

  if [ -n "${CUSTOM_IP:-}" ]; then
    validate_ipv4 "$CUSTOM_IP" || {
      echo "错误：无效的自定义管理 IP：$CUSTOM_IP" >&2
      exit 1
    }
  fi

  if [ "${PROFILE:-}" = "jz07uv10" ]; then
    # 阻止 openstick-tweaks 硬依赖 +rootfs-resizer 拉回 00_rootfs_resizer（会无条件 reboot）。
    TWEAKS_MK="package/feeds/openstick/openstick-tweaks/Makefile"
    if [ ! -f "$TWEAKS_MK" ]; then
      TWEAKS_MK="feeds/openstick/utils/openstick-tweaks/Makefile"
    fi
    [ -f "$TWEAKS_MK" ] || {
      echo "错误：找不到 openstick-tweaks/Makefile" >&2
      exit 1
    }
    python3 - "$TWEAKS_MK" <<'PY'
import re, sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
new_text, count = re.subn(r"(?<!\S)\+rootfs-resizer(?!\S)", "", text)
new_text = re.sub(r"[ \t]{2,}", " ", new_text)
new_text = re.sub(r"[ \t]+$", "", new_text, flags=re.M)
if count != 1 or "+rootfs-resizer" in new_text:
    raise SystemExit(f"错误：{path} 中 +rootfs-resizer 匹配次数异常：{count}")
path.write_text(new_text, encoding="utf-8")
PY

    # 管理 IP 默认 192.168.41.1；显式 __ip__ 经 CUSTOM_IP 汇聚到同一次改写。
    EFFECTIVE_IP="${CUSTOM_IP:-192.168.41.1}"
    CONFIG_GENERATE=package/base-files/files/bin/config_generate
    grep -Fq 'lan) ipad=${ipaddr:-"192.168.1.1"} ;;' "$CONFIG_GENERATE" || {
      echo "错误：找不到 config_generate 的 LAN 默认地址" >&2
      exit 1
    }
    sed -i '/lan) ipad=/s/"192\.168\.1\.1"/"'"$EFFECTIVE_IP"'"/' "$CONFIG_GENERATE"
    grep -Fq 'lan) ipad=${ipaddr:-"'"$EFFECTIVE_IP"'"} ;;' "$CONFIG_GENERATE" || {
      echo "错误：管理 IP 改写未生效（config_generate -> $EFFECTIVE_IP）" >&2
      exit 1
    }

    # DHCP 不下发默认网关与 DNS：仅改写 config dhcp lan 段，使用两条 list dhcp_option。
    DHCP_CONF=package/network/services/dnsmasq/files/dhcp.conf
    [ -f "$DHCP_CONF" ] || {
      echo "错误：找不到 $DHCP_CONF" >&2
      exit 1
    }
    python3 - "$DHCP_CONF" <<'PY'
import re, sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
pattern = re.compile(r"(^config dhcp lan\n(?:(?!^config ).*\n?)*)", re.M)
match = pattern.search(text)
if not match:
    raise SystemExit("错误：未找到 config dhcp lan 段")
block = match.group(1)
lines = [
    line for line in block.splitlines(keepends=True)
    if not re.match(r"^\s*(option|list)\s+dhcp_option\s+['\"]?[36]['\"]?\s*$", line)
    and not re.match(r"^\s*option\s+dhcp_option\s+", line)
]
header = lines[0]
body = "".join(lines[1:])
if body and not body.endswith("\n"):
    body += "\n"
new_block = header + "\tlist dhcp_option '3'\n\tlist dhcp_option '6'\n" + body
updated = text[:match.start()] + new_block + text[match.end():]
path.write_text(updated, encoding="utf-8")

# 回读验证 LAN 段恰好两条 list dhcp_option 且无旧标量。
check = pattern.search(path.read_text(encoding="utf-8"))
assert check is not None
lan = check.group(1)
lists = re.findall(r"^\s*list dhcp_option '[^']+'$", lan, re.M)
assert lists == ["\tlist dhcp_option '3'", "\tlist dhcp_option '6'"], lists
assert not re.search(r"^\s*option dhcp_option\b", lan, re.M), lan
PY

    # 完整 JZ07 系统移除 Liquid 默认脚本，注入 Argon 一次性默认（保留仍有效的用户选择），
    # 并将使用指南从 /index.html 迁至 /guide.html，由 luci-base 提供 /。
    rm -f files/etc/uci-defaults/40_luci-theme-liquid-default
    mkdir -p files/etc/uci-defaults
    cat > files/etc/uci-defaults/40_luci-theme-argon-default <<'EOF'
#!/bin/sh

[ -d /www/luci-static/argon ] || exit 0

uci set luci.themes.Argon=/luci-static/argon
if [ ! -d /www/luci-static/liquid ]; then
	uci -q delete luci.themes.Liquid || true
fi

current_theme=$(uci -q get luci.main.mediaurlbase)
if [ -z "$current_theme" ] || [ ! -d "/www${current_theme}" ]; then
	uci set luci.main.mediaurlbase=/luci-static/argon
fi

uci commit luci
exit 0
EOF
    chmod 0755 files/etc/uci-defaults/40_luci-theme-argon-default

    if [ -f files/www/index.html ]; then
      mv files/www/index.html files/www/guide.html
    fi
    [ -f files/www/guide.html ] && [ ! -e files/www/index.html ] || {
      echo "错误：JZ07U_V10 指南未迁移至 files/www/guide.html" >&2
      exit 1
    }

    # root 默认登录 shell 改为 /bin/bash；仅改写 root 账户，/bin/sh 仍保持 BusyBox ash。
    PASSWD_FILE="package/base-files/files/etc/passwd"
    [ -f "$PASSWD_FILE" ] || {
      echo "错误：找不到 $PASSWD_FILE" >&2
      exit 1
    }
    python3 - "$PASSWD_FILE" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
changed = 0
out = []
for line in lines:
    if line.startswith("root:"):
        ending = "\n" if line.endswith("\n") else ""
        fields = line.rstrip("\r\n").split(":")
        if len(fields) != 7 or fields[6] != "/bin/ash":
            raise SystemExit(f"错误：意外的 root passwd 行：{line!r}")
        fields[6] = "/bin/bash"
        out.append(":".join(fields) + ending)
        changed += 1
    else:
        out.append(line)
if changed != 1:
    raise SystemExit(f"错误：预期仅改写 1 行 root passwd，实际 {changed}")
path.write_text("".join(out), encoding="utf-8")
PY

    # JZ07U_V10 完整系统默认无线：仅对板载 wcn36xx 首次探测生成带随机密钥的 2.4GHz WPA2 AP，
    # 不影响外接 PHY、其他机型和已有无线配置。
    patch -p1 --fuzz=0 < "$GITHUB_WORKSPACE/patches/msm89xx-jz07uv10-wifi-defaults.patch"
    grep -Fq 'JZ07U_V10' package/network/config/wifi-scripts/files/lib/wifi/mac80211.uc || {
      echo "错误：JZ07U_V10 无线默认热点 patch 未生效" >&2
      exit 1
    }

    mkdir -p package/utils/jz07uv10-powerd files/etc/rc.button
    cp -r "$GITHUB_WORKSPACE/package-overlay/utils/jz07uv10-powerd/." \
      package/utils/jz07uv10-powerd/
    # The PM8916 evdev listener owns KEY_POWER in this image.
    printf '#!/bin/sh\nexit 0\n' > files/etc/rc.button/power
    chmod 0755 files/etc/rc.button/power
  elif [ -n "${CUSTOM_IP:-}" ]; then
    sed -i "s/192\.168\.1\.1/${CUSTOM_IP}/g" package/base-files/files/bin/config_generate
    grep -Fq "$CUSTOM_IP" package/base-files/files/bin/config_generate || {
      echo "错误：管理 IP 改写未生效（config_generate -> $CUSTOM_IP）" >&2
      exit 1
    }
  fi
fi

# 添加 JZ07U_V10 设备支持（DTS + device profile）
# 注入失败必须中断脚本：否则 patch 上下文漂移时 profile 不会被写入，
# make defconfig 会静默把 DEVICE_openstick-jz07uv10 裁掉，CI 却"成功"产出
# 默认机型（ufi003）的固件 —— 那是一份没有基带、也不是本机型号的固件。
cp "$GITHUB_WORKSPACE/dts/msm8916-thwc-jz07uv10.dts" target/linux/msm89xx/dts/
if [ "${PROFILE:-}" = "jz07uv10" ] && [ "${JZ07UV10_RESCUE:-0}" != "1" ]; then
  cat >> target/linux/msm89xx/dts/msm8916-thwc-jz07uv10.dts <<'EOF'

&led_g {
	linux,default-trigger = "timer";
};
EOF
  for kv in 6.12 6.18; do
    [ -f "target/linux/msm89xx/config-$kv" ] || continue
    mkdir -p "target/linux/msm89xx/patches-$kv"
    cp "$GITHUB_WORKSPACE/patches/jz07uv10-pm8941-initial-power-key.patch" \
      "target/linux/msm89xx/patches-$kv/995-jz07uv10-pm8941-initial-power-key.patch"
  done
fi
# --fuzz=0：GNU patch 的默认 fuzz 是 2，上下文漂移时它会打印
# "Hunk #N succeeded ... (fuzz Y)" 但退出码仍是 0，set -e 拦不住 →
# patch 可能被静默应用到别处，CI 会产出一份"注入没生效但构建成功"的固件。
# --fuzz=0 让任何上下文漂移都变成非零退出 → 脚本中断 → 响亮失败。
patch -p1 --fuzz=0 < "$GITHUB_WORKSPACE/patches/msm89xx-add-jz07uv10-device.patch"
grep -q 'openstick-jz07uv10' target/linux/msm89xx/image/msm8916.mk || {
	echo "错误：JZ07U_V10 profile 注入失败（patch 未生效）" >&2
	exit 1
}

# 为完整系统内核打开 USB configfs gadget + 原生 RNDIS 函数。
#
# 完整系统的 config-6.12 / config-6.18 原本只有 CONFIG_USB_GADGET=y，
# 内核只能用 legacy g_ether。它的 VID/PID 是 0x18d1:0x0002 —— 恰好是
# Google ADB 的经典 ID，Windows 会把设备枚举成 ADB 端口，而设备端并没有
# adbd 在跑，于是 adb devices 为空，RNDIS 更不会出现。
#
# 这段注入放在 rescue 分支之外：完整系统与 rescue 都要 configfs RNDIS，
# 两边的取值完全一致（rescue 段随后的 set_config_value 是幂等覆盖）。
#
# CONFIG_USB_CONFIGFS 会暴露一组 USB_CONFIGFS_* 子选项。只写父选项会让
# 这些子选项在无 TTY 的 CI 中成为 NEW，syncconfig 随后因等待输入而失败。
# patch 里已经显式写全了子选项集合。
n_usb_cfg=0
for kv in 6.12 6.18; do
  cfg="target/linux/msm89xx/config-$kv"
  [ -f "$cfg" ] || continue
  # --fuzz=0：上下文漂移必须响亮失败，而不是带着 fuzz 静默生效
  patch -p1 --fuzz=0 < "$GITHUB_WORKSPACE/patches/msm89xx-enable-usb-configfs-rndis-$kv.patch"
  grep -q '^CONFIG_USB_CONFIGFS=y$' "$cfg" || {
    echo "错误：USB configfs patch 未生效（$cfg）" >&2
    exit 1
  }
  grep -q '^CONFIG_USB_CONFIGFS_RNDIS=y$' "$cfg" || {
    echo "错误：USB configfs RNDIS patch 未生效（$cfg）" >&2
    exit 1
  }
  n_usb_cfg=$((n_usb_cfg + 1))
done
[ "$n_usb_cfg" -gt 0 ] || {
  echo "错误：未找到任何可用的 msm89xx 内核 config（6.12 / 6.18），无法启用 USB configfs RNDIS" >&2
  exit 1
}

# 打开 PM8916 电池/充电驱动（内核 6.12 / 6.18 主线均已含驱动本体，只是 config 没开）
# 同时修正 mf32 / mf601 的 PM8916 充电与 BMS 节点：
#   1) 属性名：6.12/6.18 的 pm8916_lbc 驱动读 qcom,fast-charge-safe-voltage /
#      qcom,fast-charge-safe-current，旧名 qcom,vdd-safe / qcom,ibat-safe 读不到 →
#      驱动 probe 失败；mf32 还把 pm8916_charger 用作 extcon，会连带影响 USB OTG 识别。
#   2) 中断名：mf601 的 charger@1000 / vm-bms@4000 只有 interrupts 没有 interrupt-names，
#      而主线 pm8916_lbc / pm8916_bms_vm 用 platform_get_irq_byname() 取 "usb_vbus" /
#      "fifo"，取不到就 probe 失败 → 驱动起不来。补的名字与 pm8916.dtsi 共享节点的
#      命名表一致（usb_vbus = SPMI 0x13 索引 1，fifo = SPMI 0x40 索引 4），
#      中断号本身不改动。
# --fuzz=0：上下文漂移必须响亮失败，而不是带着 fuzz 静默生效
patch -p1 --fuzz=0 < "$GITHUB_WORKSPACE/patches/msm89xx-fix-pm8916-charger-bms-dts.patch"
grep -q 'qcom,fast-charge-safe-voltage' target/linux/msm89xx/dts/msm8916-ufi-mf601.dts || {
	echo "错误：mf601 充电属性修正 patch 未生效" >&2
	exit 1
}
grep -q 'interrupt-names = "usb_vbus";' target/linux/msm89xx/dts/msm8916-ufi-mf601.dts || {
	echo "错误：mf601 充电/BMS 中断名修正 patch 未生效" >&2
	exit 1
}
# 旧属性名必须彻底消失：若 patch 因上下文漂移被静默应用（fuzz）到别处，
# 上面的正向 grep 可能仍 PASS，但驱动读不到属性 → probe 失败。
if grep -q 'qcom,vdd-safe\|qcom,ibat-safe' \
        target/linux/msm89xx/dts/msm8916-ufi-mf32.dts \
        target/linux/msm89xx/dts/msm8916-ufi-mf601.dts; then
	echo "错误：旧充电属性名仍然存在（patch 可能未按预期生效）" >&2
	exit 1
fi

# 内核 config 按版本分文件打 patch：锁定树只有 config-6.12，master 树有 config-6.18，
# 单个双目标 patch 在缺失目标文件时会报错并中断 CI
n_pm_cfg=0
for kv in 6.12 6.18; do
  cfg="target/linux/msm89xx/config-$kv"
  [ -f "$cfg" ] || continue
  # --fuzz=0：上下文漂移必须响亮失败，而不是带着 fuzz 静默生效
  patch -p1 --fuzz=0 < "$GITHUB_WORKSPACE/patches/msm89xx-enable-pm8916-power-drivers-$kv.patch"
  grep -q 'CONFIG_BATTERY_PM8916_BMS_VM=y' "$cfg" || {
    echo "错误：PM8916 电池驱动 patch 未生效（$cfg）" >&2
    exit 1
  }
  grep -q 'CONFIG_CHARGER_PM8916_LBC=y' "$cfg" || {
    echo "错误：PM8916 充电驱动 patch 未生效（$cfg）" >&2
    exit 1
  }
  n_pm_cfg=$((n_pm_cfg + 1))
done
[ "$n_pm_cfg" -gt 0 ] || {
  echo "错误：未找到任何可用的 msm89xx 内核 config（6.12 / 6.18）" >&2
  exit 1
}

# 修正 sdhc_2 的复位源：immortalwrt 自维护的 dts 拷贝里写成了 GCC_SDCC1_BCR(36)，
# 而 sdhc_2 应使用 GCC_SDCC2_BCR(37) —— 两者是不同寄存器，用错会复位错模块。
# SD 卡供电不在这里加：主线内核只读 vmmc-supply / vqmmc-supply，
# 且 msm8916-pm8916.dtsi 已给 &sdhc_2 配好 l11(固定 2.95V) / l12(1.8~2.95V)。
# --fuzz=0：上下文漂移必须响亮失败，而不是带着 fuzz 静默生效
patch -p1 --fuzz=0 < "$GITHUB_WORKSPACE/patches/msm89xx-fix-sdhc2-reset.patch"
grep -q 'GCC_SDCC2_BCR' target/linux/msm89xx/dts/msm8916.dtsi || {
	echo "错误：sdhc_2 复位源修正 patch 未生效" >&2
	exit 1
}

# 内核启动阶段标记插桩（仅诊断用，默认关闭）。
#
# 内核在这块板子上会在打印任何东西之前就假死，因此无法从日志判断它死在哪一步。
# 这个补丁在内核启动路径的 8 个位置往一个固定物理地址（0x8ef00000）写入递增的
# 32-bit 魔数（0xA1000001..0xA1000008）；假死后经 fastboot 读回该地址，
# 最后一个魔数就说明内核走到了哪一步。
#
# 补丁不是直接 patch 内核源码树（那时它还不存在），而是放进 OpenWrt 的平台
# patch 目录，由 include/kernel.mk 的 PATCH_DIR 机制在 Kernel/Prepare 阶段
# 自动应用（include/quilt.mk 的 PatchDir 宏按文件名排序依次应用）。
#
# 该补丁会改变内核行为，只用于诊断轮，绝不能进入发布镜像。
if [ "${JZ07UV10_PROBE:-0}" = "1" ]; then
  mkdir -p target/linux/msm89xx/patches-6.12
  cp "$GITHUB_WORKSPACE/patches/jz07uv10-kernel-bootstage-probe-6.12.patch" \
     target/linux/msm89xx/patches-6.12/
  test -s target/linux/msm89xx/patches-6.12/jz07uv10-kernel-bootstage-probe-6.12.patch || {
    echo "错误：插桩 patch 注入失败" >&2
    exit 1
  }
  # 设备 DTS 必须同时保留标记页，否则分配器会把它当普通 RAM 用掉
  grep -q 'jz07uv10-stage-probe@8ef00000' target/linux/msm89xx/dts/msm8916-thwc-jz07uv10.dts || {
    echo "错误：插桩版缺少标记页的 reserved-memory 节点" >&2
    exit 1
  }
fi

# 独立 JZ07U rescue profile：只生成 initramfs 启动镜像，不改变常规固件配置。
# 内核 gadget 配置必须内建；仅把 gc/adbd 软件包放入 rootfs 不会启用 configfs。
if [ "${JZ07UV10_RESCUE:-0}" = "1" ]; then
  grep -q '^CONFIG_TARGET_msm89xx_msm8916_DEVICE_openstick-jz07uv10=y$' .config || {
    echo "错误：rescue 模式要求 JZ07U_V10 profile" >&2
    exit 1
  }

  set_config_value() {
    local file="$1" symbol="$2" value="$3"
    if grep -q "^${symbol}=" "$file"; then
      sed -i "s|^${symbol}=.*|${symbol}=${value}|" "$file"
    elif grep -q "^# ${symbol} is not set$" "$file"; then
      sed -i "s|^# ${symbol} is not set$|${symbol}=${value}|" "$file"
    else
      printf '%s=%s\n' "$symbol" "$value" >> "$file"
    fi
  }

  disable_config_value() {
    local file="$1" symbol="$2"
    if grep -q "^${symbol}=" "$file"; then
      sed -i "s|^${symbol}=.*|# ${symbol} is not set|" "$file"
    elif ! grep -q "^# ${symbol} is not set$" "$file"; then
      printf '# %s is not set\n' "$symbol" >> "$file"
    fi
  }

  # initramfs 必须内嵌并使用 gzip；包裁剪在第一次 make defconfig 后执行，
  # 这样才能看到并关闭核心包中的全部非救援默认项。
  python3 "$GITHUB_WORKSPACE/tools/configure_jz07uv10_rescue.py" \
    prepare --config .config

  # CONFIG_USB_CONFIGFS 会暴露一组 USB_CONFIGFS_* 子选项。只写父选项会让
  # 这些子选项在无 TTY 的 CI 中成为 NEW，syncconfig 随后因等待输入而失败。
  # 必须显式给出完整子选项集合；救援模式只启用原生 configfs RNDIS。
  usb_configfs_children="
USB_CONFIGFS_SERIAL
USB_CONFIGFS_ACM
USB_CONFIGFS_OBEX
USB_CONFIGFS_NCM
USB_CONFIGFS_ECM
USB_CONFIGFS_ECM_SUBSET
USB_CONFIGFS_EEM
USB_CONFIGFS_PHONET
USB_CONFIGFS_MASS_STORAGE
USB_CONFIGFS_F_LB_SS
USB_CONFIGFS_F_FS
USB_CONFIGFS_F_UAC1
USB_CONFIGFS_F_UAC1_LEGACY
USB_CONFIGFS_F_UAC2
USB_CONFIGFS_F_MIDI
USB_CONFIGFS_F_MIDI2
USB_CONFIGFS_F_HID
USB_CONFIGFS_F_UVC
USB_CONFIGFS_F_PRINTER
USB_CONFIGFS_F_TCM
"

  n_rescue_kernel_configs=0
  for kv in 6.12 6.18; do
    kernel_config="target/linux/msm89xx/config-${kv}"
    [ -f "$kernel_config" ] || continue
    set_config_value "$kernel_config" CONFIG_USB_CONFIGFS y
    set_config_value "$kernel_config" CONFIG_USB_CONFIGFS_RNDIS y
    for symbol in $usb_configfs_children; do
      disable_config_value "$kernel_config" "CONFIG_${symbol}"
    done
    n_rescue_kernel_configs=$((n_rescue_kernel_configs + 1))
  done
  [ "$n_rescue_kernel_configs" -gt 0 ] || {
    echo "错误：未找到 msm89xx 6.12/6.18 内核配置，无法启用 rescue RNDIS" >&2
    exit 1
  }
fi

