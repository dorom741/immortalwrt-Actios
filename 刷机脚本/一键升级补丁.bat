@echo off
chcp 65001 >nul
@title 一键刷入openwrt 补丁
color 1f

rem ============================================================
rem [!] 本脚本在 JZ07U_V10 上【完全不可用】——请勿执行
rem
rem 原因：该机原厂 aboot 的 fastboot 命令分派表被厂商裁剪过，
rem       只剩 getvar: / download: / version，
rem       flash: / erase: / reboot / continue / oem / setvar: /
rem       get_staged 在二进制中【根本不存在】（不是刷坏）。
rem       => 本脚本的 fastboot erase / flash / reboot 全部会报
rem          remote: 'unknown command'，且【boot 分区不会被写入】。
rem
rem 正确路线（9008 EDL，已实测可用）：
rem   1) 短接 FB 焊盘进 9008，用 QFIL / MiKo + tmp/jz07uv10/flash/
rem      下的 rawprogram0.xml + patch0.xml 刷入；
rem   2) 基带备份【不要】用 fastboot oem dump + get_staged
rem      （lk2nd/aboot.bin 里也没有 get_staged），改用 root 直读：
rem        adb shell su -c "dd if=/dev/block/bootdevice/by-name/fsg of=/sdcard/fsg.mbn bs=4096"
rem
rem 取证与完整方案：docs/research/2026-12-08-jz07uv10-fastboot-diag-analysis.md
rem ============================================================
mode con cols=100 lines=30

@echo adb重启到fastboot模式（如果已在fastboot模式，出现error: no devices/emulators found属正常）
adb reboot bootloader
set /p a=确认执行？（输入1继续，0退出）：
if /i '%a%'=='0' goto end
timeout /NOBREAK 3
fastboot erase boot
fastboot flash boot boot.img
timeout /NOBREAK 3
fastboot erase rootfs
fastboot -S 200m flash rootfs system.img
timeout /NOBREAK 3
fastboot reboot
@echo 刷入完成，重启中...
timeout 5
pause

:end
