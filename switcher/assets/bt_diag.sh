#!/system/bin/sh
# OneOS Bluetooth Diagnostic Collector (RF-09 / M5)
# Collects all 5 Bluetooth layers in a single read-only run:
#   1. Hardware / Kernel / Serial / rfkill
#   2. Firmware & /efs MAC availability (strictly read-only, MAC masked)
#   3. HAL & VINTF (HIDL 2.1 vs AIDL, lshal, service list, oneos_btaudio)
#   4. Audio & Properties (A2DP offload/software props, bluetooth_manager, audio_policy)
#   5. Permissions, SELinux & Logs (avc, HCI, OneOSBtAudio, BTAudio)
#
# Usage:
#   bt_diag.sh [auto|host|guest] [stage_dir] [output_file]

set -u

MODE="${1:-auto}"
STAGE="${2:-/data/local/tmp/oneos}"
OUT_ARG="${3:-}"

BB=""
for b in /data/adb/ksu/bin/busybox /data/adb/ap/bin/busybox /data/adb/magisk/busybox; do
    if [ -x "$b" ]; then
        BB="$b"
        break
    fi
done

TS="$(date +%Y%m%d_%H%M%S 2>/dev/null || echo 0)"
ISO="$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo unknown)"

if [ -n "$OUT_ARG" ]; then
    OUT="$OUT_ARG"
    mkdir -p "$(dirname "$OUT")" 2>/dev/null || true
else
    LOG_DIR="$STAGE/logs"
    mkdir -p "$LOG_DIR" 2>/dev/null || LOG_DIR="/data/local/tmp"
    chmod 0700 "$LOG_DIR" 2>/dev/null || true
    OUT="$LOG_DIR/bt_diag_${MODE}_${TS}.log"
fi

mask_mac() {
    sed -E 's/([0-9A-Fa-f]{2}:){4}([0-9A-Fa-f]{2}:[0-9A-Fa-f]{2})/XX:XX:XX:XX:\2/g'
}

run_cap() {
    _sec="$1"
    shift
    if command -v timeout >/dev/null 2>&1; then
        timeout "$_sec" "$@" 2>&1 || true
    else
        "$@" 2>&1 || true
    fi
}

GUEST_PID=""
if [ "$MODE" = "guest" ] || [ "$MODE" = "auto" ]; then
    if [ -s "$STAGE/guest_mntns" ] && [ -n "$BB" ]; then
        GUEST_PID="$(pidof system_server 2>/dev/null | awk '{print $1}')"
        [ -n "$GUEST_PID" ] || GUEST_PID="$(pidof surfaceflinger 2>/dev/null | awk '{print $1}')"
    fi
fi

gx() {
    if [ -n "$GUEST_PID" ] && [ -n "$BB" ]; then
        run_cap 12 "$BB" nsenter -t "$GUEST_PID" -m /system/bin/sh /data/oneos_genv.sh "$@"
    else
        run_cap 12 "$@"
    fi
}

collect() {
    echo "================================================================"
    echo "OneOS Bluetooth Diagnostic Report (RF-09)"
    echo "Timestamp : $ISO"
    echo "Mode      : $MODE (guest_pid=${GUEST_PID:-none})"
    echo "Stage     : $STAGE"
    echo "Device    : $(getprop ro.product.model 2>/dev/null) / $(getprop ro.soc.model 2>/dev/null) (sku=$(getprop ro.boot.product.vendor.sku 2>/dev/null))"
    echo "Host SDK  : $(getprop ro.build.version.sdk 2>/dev/null) / One UI $(getprop ro.build.version.oneui 2>/dev/null)"
    echo "Kernel    : $(uname -r 2>/dev/null)"
    echo "================================================================"

    echo ""
    echo "## [Layer 1] Hardware / Kernel / Serial / rfkill"
    for rf in /sys/class/rfkill/rfkill*; do
        [ -d "$rf" ] || continue
        _rn="$(cat "$rf/name" 2>/dev/null || echo ?)"
        _rt="$(cat "$rf/type" 2>/dev/null || echo ?)"
        _rs="$(cat "$rf/state" 2>/dev/null || echo ?)"
        echo "  ${rf##*/}: name=$_rn type=$_rt state=$_rs"
    done
    echo "  Serial / BT device nodes:"
    ls -laZ /dev/ttyHS* /dev/btpower /dev/smd* /dev/hci* 2>/dev/null || echo "  (none matched)"

    echo ""
    echo "## [Layer 2] Firmware & /efs MAC (strictly read-only)"
    for p in /efs/bluetooth /efs/bluetooth/bt_addr /mnt/vendor/efs/bluetooth /mnt/vendor/efs/bluetooth/bt_addr; do
        if [ -e "$p" ]; then
            ls -ldZ "$p" 2>/dev/null || ls -ld "$p" 2>/dev/null || true
            if [ -f "$p" ] && [ -r "$p" ]; then
                echo "  content(masked): $(head -c 32 "$p" 2>/dev/null | tr -cd '0-9A-Fa-f:' | mask_mac)"
            fi
        fi
    done
    echo "  Vendor BT firmware files:"
    find /vendor/firmware /vendor/firmware_mnt /odm/firmware -maxdepth 3 \
        \( -name '*.tlv' -o -name '*.nvm' -o -name '*.hcd' -o -name '*btfw*' \) 2>/dev/null | head -n 30 || true

    echo ""
    echo "## [Layer 3] HAL, VINTF & oneos_btaudio Bridge"
    echo "  VINTF manifests declaring bluetooth:"
    grep -rn 'bluetooth' /vendor/etc/vintf/ /odm/etc/vintf/ 2>/dev/null | grep -E '<name>|<fqname>|<version>|format=' | head -n 40 || true
    echo "  lshal (bluetooth):"
    run_cap 8 lshal 2>/dev/null | grep -i bluetooth | head -n 40 || true
    echo "  service list (bluetooth):"
    gx /system/bin/service list | grep -i bluetooth | head -n 40 || true
    if [ -x "$STAGE/oneos_btaudio" ]; then
        echo "  oneos_btaudio --check:"
        run_cap 6 "$STAGE/oneos_btaudio" --check || true
    fi
    echo "  Active BT/Audio processes:"
    for proc in oneos_btaudio audioserver com.android.bluetooth; do
        echo "    $proc: pids=$(pidof "$proc" 2>/dev/null || echo none)"
    done
    if [ -f "$STAGE/oneos_btaudio.log" ]; then
        echo "  oneos_btaudio.log (last 40 lines):"
        tail -n 40 "$STAGE/oneos_btaudio.log" 2>/dev/null | sed 's/^/    /'
    fi

    echo ""
    echo "## [Layer 4] Properties, BluetoothManager & AudioPolicy"
    echo "  Bluetooth properties:"
    getprop 2>/dev/null | grep -iE 'bt|blue|a2dp|leaudio|btaudio' | grep -ivE 'mac|addr|serial|imei' | sort | head -n 80 || true
    echo "  dumpsys bluetooth_manager (header + activity):"
    gx /system/bin/dumpsys bluetooth_manager | head -n 65 | mask_mac || true
    echo "  dumpsys media.audio_policy (Config source + HW modules + A2DP):"
    gx /system/bin/dumpsys media.audio_policy | grep -E 'Config source|Hardware modules|Handle:|AUDIO_DEVICE_OUT_BLUETOOTH_A2DP|AUDIO_DEVICE_OUT_BLUETOOTH_SCO|bluetooth' | head -n 60 || true

    echo ""
    echo "## [Layer 5] Permissions, SELinux & Logs"
    echo "  SELinux enforce: $(getenforce 2>/dev/null || cat /sys/fs/selinux/enforce 2>/dev/null || echo unknown)"
    for d in /data/misc/bluedroid /data/misc/bluetooth /data/misc/bluetooth/logs \
             "$STAGE/data/misc/bluedroid" "$STAGE/data/misc/bluetooth" "$STAGE/data/misc/bluetooth/logs"; do
        [ -e "$d" ] && ls -ldZ "$d" 2>/dev/null || true
    done
    echo "  dmesg (bluetooth/rfkill/hwbinder/avc):"
    dmesg 2>/dev/null | grep -iE 'bluetooth|rfkill|btpower|hwbinder|avc.*(blue|bt_|audio)' | tail -n 60 | mask_mac || true
    echo "  logcat -b all (Bluetooth/HCI/HAL/OneOSBtAudio/avc, last 200 matches):"
    run_cap 10 logcat -d -b all 2>/dev/null | grep -iE 'BluetoothAudio|OneOSBtAudio|BTAudio|hal_bluetooth|IBluetoothHci|bluetooth-a2dp|bt_main_thread|FetchAudioProvider|VINTF.*blue|avc:.*(blue|bt_)' | tail -n 200 | mask_mac || true
}

umask 077
collect > "$OUT" 2>&1
chmod 0600 "$OUT" 2>/dev/null || true

echo "bt_diag: report written to $OUT ($(wc -l < "$OUT" 2>/dev/null || echo 0) lines)"
