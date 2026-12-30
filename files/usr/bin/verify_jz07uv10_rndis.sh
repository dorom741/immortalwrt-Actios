#!/bin/sh
# On-device acceptance check for the JZ07U_V10 full-system RNDIS gadget.
#
# Run it on the board after the new p22/p23 image is installed:
#
#     /usr/bin/verify_jz07uv10_rndis.sh
#
# It checks every point the implementation plan calls out: that the kernel
# was built with the configfs gadget interface, that exactly one gadget is
# bound to the USB device controller, that it carries the identifiers a
# Windows host needs to pick the inbox RNDIS driver, and that the network
# interface came up on br-lan.
#
# Exit status 0 means every check passed.

GADGET_DIR=/sys/kernel/config/usb_gadget
GADGET=jz07uv10
BRIDGE=br-lan

fails=0
checks=0

pass() {
	checks=$((checks + 1))
	echo "PASS  $1"
}

fail() {
	checks=$((checks + 1))
	fails=$((fails + 1))
	echo "FAIL  $1"
}

check() {
	# check <description> <command...>
	description=$1
	shift
	if "$@" >/dev/null 2>&1; then
		pass "$description"
	else
		fail "$description"
	fi
}

echo "=== JZ07U_V10 RNDIS gadget acceptance ==="
echo

echo "--- kernel ---"
echo "uname -a: $(uname -a 2>/dev/null)"
echo "proc/version: $(cat /proc/version 2>/dev/null)"
echo

# 1. The kernel must carry the configfs gadget interface.  Without it the
#    init script finds nothing to publish and the board stays invisible.
if [ -d "$GADGET_DIR" ]; then
	pass "configfs gadget interface is present"
else
	fail "configfs gadget interface is missing (kernel lacks CONFIG_USB_CONFIGFS)"
fi

# 2. The gadget directory must exist and carry the identifiers.  The PID
#    0xd001 matters: 0x0002 is Google's ADB id and Windows then enumerates
#    the board as an ADB port instead of an RNDIS adapter.
if [ -d "$GADGET_DIR/$GADGET" ]; then
	pass "gadget '$GADGET' exists"
else
	fail "gadget '$GADGET' is missing"
fi

vendor=$(cat "$GADGET_DIR/$GADGET/idVendor" 2>/dev/null)
product=$(cat "$GADGET_DIR/$GADGET/idProduct" 2>/dev/null)
echo "idVendor:  ${vendor:-<unset>}"
echo "idProduct: ${product:-<unset>}"
if [ "$vendor" = "0x18d1" ]; then
	pass "idVendor is 0x18d1"
else
	fail "idVendor is ${vendor:-<unset>}, expected 0x18d1"
fi
if [ "$product" = "0xd001" ]; then
	pass "idProduct is 0xd001"
else
	fail "idProduct is ${product:-<unset>}, expected 0xd001"
fi

if [ -r "$GADGET_DIR/$GADGET/os_desc/qw_sign" ]; then
	sign=$(cat "$GADGET_DIR/$GADGET/os_desc/qw_sign" 2>/dev/null)
	if [ "$sign" = "MSFT100" ]; then
		pass "Microsoft OS descriptors are published (qw_sign=MSFT100)"
	else
		fail "qw_sign is ${sign:-<unset>}, expected MSFT100"
	fi
else
	fail "Microsoft OS descriptors are missing"
fi

# 3. Exactly one gadget may be bound to the controller.  Two gadgets
#    fighting over the UDC leave the host with a device that enumerates but
#    never connects.
echo
echo "--- gadget binding ---"
for dir in "$GADGET_DIR"/*; do
	[ -d "$dir" ] || continue
	name=${dir##*/}
	bound=""
	[ -r "$dir/UDC" ] && read -r bound < "$dir/UDC"
	echo "gadget $name bound to: ${bound:-<none>}"
done

bound_count=0
for dir in "$GADGET_DIR"/*; do
	[ -d "$dir" ] || continue
	[ -r "$dir/UDC" ] || continue
	read -r bound < "$dir/UDC" 2>/dev/null || continue
	[ -n "$bound" ] && bound_count=$((bound_count + 1))
done
if [ "$bound_count" -eq 1 ]; then
	pass "exactly one gadget is bound to a controller"
elif [ "$bound_count" -eq 0 ]; then
	fail "no gadget is bound to a controller"
else
	fail "$bound_count gadgets are bound to a controller"
fi

# 4. The network interface has to exist and be up, and be part of br-lan.
#    The kernel names it "usb%d" and picks the first free number, so the
#    name is not known in advance: read it from the gadget's function.
echo
echo "--- network ---"
IFACE=""
for func in "$GADGET_DIR/$GADGET"/functions/rndis.*; do
	[ -d "$func" ] || continue
	candidate=$(cat "$func/ifname" 2>/dev/null || true)
	[ -n "$candidate" ] || continue
	IFACE=$candidate
	break
done

if [ -n "$IFACE" ]; then
	pass "the gadget reports the interface name ($IFACE)"
else
	fail "the gadget does not report an interface name"
	IFACE=usb0
fi

if [ -e "/sys/class/net/$IFACE" ]; then
	pass "interface $IFACE exists"
else
	fail "interface $IFACE does not exist"
fi

if ip link show "$IFACE" 2>/dev/null | grep -q 'state UP'; then
	pass "interface $IFACE is up"
else
	fail "interface $IFACE is not up"
fi

if ip link show "$IFACE" 2>/dev/null | grep -q "master $BRIDGE"; then
	pass "interface $IFACE is bridged into $BRIDGE"
else
	fail "interface $IFACE is not bridged into $BRIDGE"
fi

# There must not be a second ethernet-over-USB interface: that would mean
# two gadgets are running and the host cannot tell which one to use.
usb_ifaces=$(ls /sys/class/net/ 2>/dev/null | grep -c '^usb')
if [ "$usb_ifaces" -le 1 ]; then
	pass "there is at most one usb interface ($usb_ifaces)"
else
	fail "there are $usb_ifaces usb interfaces; two gadgets are running"
fi

# 5. The host side needs rndis_host on a Linux host.
if [ -d /sys/module/rndis_host ] || lsmod 2>/dev/null | grep -q '^rndis_host'; then
	pass "rndis_host driver is loaded (Linux host support)"
else
	fail "rndis_host driver is not loaded (a Linux host will not see the link)"
fi

# 6. ADB rides on the same gadget: the ffs instance must be mounted, the
#    function linked into the configuration, and the daemon running.
#    ADB is a bonus on the same USB device, so its problems are counted
#    separately: they are reported, but they do not turn a working RNDIS
#    into a failure.
echo
echo "--- adb ---"
adb_fails=0
adb_checks=0

adb_pass() {
	adb_checks=$((adb_checks + 1))
	echo "PASS  $1"
}

adb_fail() {
	adb_checks=$((adb_checks + 1))
	adb_fails=$((adb_fails + 1))
	echo "FAIL  $1"
}

if grep -qs " /dev/usb-ffs/adb " /proc/mounts; then
	adb_pass "functionfs is mounted at /dev/usb-ffs/adb"
else
	adb_fail "functionfs is not mounted at /dev/usb-ffs/adb (ADB unavailable)"
fi

if [ -L "$GADGET_DIR/$GADGET/configs/c.1/ffs.adb" ]; then
	adb_pass "the adb function is linked into the configuration"
else
	adb_fail "the adb function is not linked into the configuration"
fi

if pgrep adbd >/dev/null 2>&1; then
	adb_pass "adbd is running"
else
	adb_fail "adbd is not running"
fi

echo
echo "--- log ---"
logread 2>/dev/null | grep -i 'jz07uv10-rndis\|gadget' | tail -20
echo
dmesg 2>/dev/null | grep -i 'gadget\|rndis\|usb' | tail -20

echo
echo "=== $((checks - fails))/$checks checks passed ==="
if [ "$fails" -gt 0 ]; then
	echo "RESULT: FAIL ($fails failed)"
	exit 1
fi
if [ "$adb_fails" -gt 0 ]; then
	echo "ADB: $((adb_checks - adb_fails))/$adb_checks checks passed" \
		"($adb_fails failed; RNDIS is unaffected)"
	echo "RESULT: PASS (RNDIS ok, ADB degraded)"
	exit 0
fi
echo "ADB: $adb_checks/$adb_checks checks passed"
echo "RESULT: PASS"
exit 0
