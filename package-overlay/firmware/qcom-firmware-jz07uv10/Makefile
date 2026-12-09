#
# Copyright (C) 2020-2022 HandsomeMod Project
#
# This is free software, licensed under the GNU General Public License v2.
# See /LICENSE for more information.
#
# JZ07U_V10 专用基带固件包
#
# 基带来源：本机 QualcommPremiumTool_backup/NON-HLOS.bin（原厂基带镜像）。
#   该镜像与 upstream 的 openstick-jz02v10-modem.bin 文件列表完全一致（53 项），
#   其中 46 项逐字节相同，仅 7 项为机型差异（mba.mbn 与 modem.b01/b18/b20/b21/b24/mdt）。
#   本包的做法：以 upstream tarball 内的 openstick-jz02v10-modem.bin 为基底提取全部
#   基带文件，再用 files/ 下的本机差异文件覆盖，得到本机专用的基带。
#
#   注意：openstick-jz07uv10-nv.bin 是从 upstream 的 openstick-jz02v10-nv.bin
#   原样复制并改名，并非从本机导出的机型专属 WCNSS NV。跨板复用 NV 的
#   板级射频校准影响尚未在实机验证；不要把它当作本机 NV 备份。
#
#   不依赖 mtools（mcopy）：upstream 的 Makefile 用 mcopy，但 CI 构建环境未安装
#   mtools 会导致编译失败，故改用自带的纯 Python3 脚本 files/extract_fat.py。
#

include $(TOPDIR)/rules.mk

PKG_NAME:=qcom-firmware-jz07uv10
PKG_VERSION:=1
PKG_RELEASE:=1

PKG_SOURCE_PROTO:=git
PKG_SOURCE_URL:=https://github.com/lkiuyu/qcom-firmware.git
PKG_SOURCE:=qcom-firmware-1034.2.4.tar.xz
PKG_SOURCE_VERSION:=e64f8cfd2a3aabe58633609f33e23c5c9d00730e

# 关键：PKG_SOURCE_SUBDIR 决定 github_archive 下载方式产出的 tarball 顶层目录名，
# 进而决定字节内容与 sha256。必须与 tarball 实际顶层目录（qcom-firmware-1034.2.4）
# 一致，否则 PKG_MIRROR_HASH 校验失败、make download 直接中断。
# 同时 unpack.mk 的 TAR_CMD 是 `tar -C $(PKG_BUILD_DIR)/..`，tarball 顶层目录
# 决定解包落点，所以 PKG_BUILD_DIR 也要用同一个 subdir 表达。
#
# 这两个变量必须在 include package.mk 之前定义（那边用 ?= 推导）。
PKG_SOURCE_SUBDIR:=qcom-firmware-1034.2.4
PKG_MIRROR_HASH:=0635114ff4d989bbfb24e7359bf6ce726398414be259a19cd4605924ed176437
PKG_BUILD_DIR:=$(BUILD_DIR)/$(PKG_NAME)-$(PKG_VERSION)/$(PKG_SOURCE_SUBDIR)

PKG_MAINTAINER:=MF601-lab <mf601-lab@local>
STRIP:=:

include $(INCLUDE_DIR)/package.mk

define Package/qcom-firmware-jz07uv10-default
  SECTION:=firmware
  CATEGORY:=Firmware
endef

define Build/Compile
	mkdir -p $(PKG_BUILD_DIR)/openstick-jz07uv10
	$(PYTHON) $(CURDIR)/files/extract_fat.py \
		$(PKG_BUILD_DIR)/openstick-jz02v10-modem.bin \
		$(PKG_BUILD_DIR)/openstick-jz07uv10
	# 用本机 NON-HLOS 的机型差异文件覆盖（其余 46 项已逐字节一致）
	cp $(CURDIR)/files/mba.mbn $(PKG_BUILD_DIR)/openstick-jz07uv10/
	cp $(CURDIR)/files/modem.b01 $(PKG_BUILD_DIR)/openstick-jz07uv10/
	cp $(CURDIR)/files/modem.b18 $(PKG_BUILD_DIR)/openstick-jz07uv10/
	cp $(CURDIR)/files/modem.b20 $(PKG_BUILD_DIR)/openstick-jz07uv10/
	cp $(CURDIR)/files/modem.b21 $(PKG_BUILD_DIR)/openstick-jz07uv10/
	cp $(CURDIR)/files/modem.b24 $(PKG_BUILD_DIR)/openstick-jz07uv10/
	cp $(CURDIR)/files/modem.mdt $(PKG_BUILD_DIR)/openstick-jz07uv10/
	cp $(CURDIR)/files/openstick-jz07uv10-nv.bin $(PKG_BUILD_DIR)/
endef

define Package/qcom-msm8916-modem-openstick-jz07uv10-firmware
  $(Package/qcom-firmware-jz07uv10-default)
  TITLE:=Qualcomm msm8916 modem firmware for JZ07U_V10
endef

define Package/qcom-msm8916-openstick-jz07uv10-wcnss-firmware
  $(Package/qcom-firmware-jz07uv10-default)
  TITLE:=Qualcomm msm8916 WIFI & Bluetooth firmware for JZ07U_V10
endef

define Package/qcom-msm8916-wcnss-openstick-jz07uv10-nv
  $(Package/qcom-firmware-jz07uv10-default)
  TITLE:=Qualcomm msm8916 WIFI nv data for JZ07U_V10
endef

define Package/qcom-msm8916-modem-openstick-jz07uv10-firmware/install
	$(INSTALL_DIR) $(1)/lib/firmware
	$(INSTALL_DATA) \
		$(PKG_BUILD_DIR)/openstick-jz07uv10/mba.mbn \
		$(1)/lib/firmware
	$(INSTALL_DATA) \
		$(PKG_BUILD_DIR)/openstick-jz07uv10/modem.* \
		$(1)/lib/firmware
endef

define Package/qcom-msm8916-openstick-jz07uv10-wcnss-firmware/install
	$(INSTALL_DIR) $(1)/lib/firmware
	$(INSTALL_DATA) \
		$(PKG_BUILD_DIR)/openstick-jz07uv10/wcnss.* \
		$(1)/lib/firmware
endef

define Package/qcom-msm8916-wcnss-openstick-jz07uv10-nv/install
	$(INSTALL_DIR) $(1)/lib/firmware/wlan/prima
	$(INSTALL_DATA) \
		$(PKG_BUILD_DIR)/openstick-jz07uv10-nv.bin \
		$(1)/lib/firmware/wlan/prima/WCNSS_qcom_wlan_nv.bin
endef

$(eval $(call BuildPackage,qcom-msm8916-modem-openstick-jz07uv10-firmware))
$(eval $(call BuildPackage,qcom-msm8916-openstick-jz07uv10-wcnss-firmware))
$(eval $(call BuildPackage,qcom-msm8916-wcnss-openstick-jz07uv10-nv))
