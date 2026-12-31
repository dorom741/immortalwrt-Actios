include $(TOPDIR)/rules.mk

PKG_NAME:=jz07uv10-powerd
PKG_VERSION:=1
PKG_RELEASE:=1

include $(INCLUDE_DIR)/package.mk

define Package/jz07uv10-powerd
  SECTION:=utils
  CATEGORY:=Utilities
  TITLE:=JZ07U_V10 power button and status light
endef

define Package/jz07uv10-powerd/conffiles
/etc/config/jz07uv10_power
endef

define Build/Prepare
	$(INSTALL_DIR) $(PKG_BUILD_DIR)
	$(CP) ./src/. $(PKG_BUILD_DIR)/
endef

define Build/Compile
	$(TARGET_CC) $(TARGET_CFLAGS) $(TARGET_CPPFLAGS) $(TARGET_LDFLAGS) \
		-o $(PKG_BUILD_DIR)/jz07uv10-powerd $(PKG_BUILD_DIR)/power.c
endef

define Package/jz07uv10-powerd/install
	$(INSTALL_DIR) $(1)/usr/sbin $(1)/etc/init.d $(1)/etc/config $(1)/lib/preinit
	$(INSTALL_BIN) $(PKG_BUILD_DIR)/jz07uv10-powerd $(1)/usr/sbin/
	$(INSTALL_BIN) ./files/jz07uv10-powerd.init $(1)/etc/init.d/jz07uv10-powerd
	$(INSTALL_DATA) ./files/jz07uv10_power $(1)/etc/config/
	$(INSTALL_DATA) ./files/06_jz07uv10_power $(1)/lib/preinit/
endef

$(eval $(call BuildPackage,jz07uv10-powerd))
