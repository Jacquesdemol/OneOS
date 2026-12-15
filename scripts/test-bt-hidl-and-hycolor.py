#!/usr/bin/env python3
"""Automated invariant tests for AIDL<->HIDL 2.1 BT bridge and OneOSHyColor."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
BTA_CPP = (ROOT / "switcher/native/oneos_btaudio.cpp").read_text(encoding="utf-8")
BTA_HIDL = (ROOT / "switcher/native/oneos_btaudio_hidl.h").read_text(encoding="utf-8")
HY_COLOR = (ROOT / "switcher/patches/OneOSHyColor.java").read_text(encoding="utf-8")
BUILD_EDM = (ROOT / "switcher/patches/build_edm_stub.sh").read_text(encoding="utf-8")
BUILD_YML = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
SWITCH_SH = (ROOT / "switcher/assets/oneos_switch.sh").read_text(encoding="utf-8")
PREPARE_SH = (ROOT / "switcher/assets/guest_prepare.sh").read_text(encoding="utf-8")
PROPS_SH = (ROOT / "switcher/assets/guest_props.sh").read_text(encoding="utf-8")
RETURN_SH = (ROOT / "switcher/assets/return_to_oneui.sh").read_text(encoding="utf-8")
GITIGNORE = (ROOT / ".gitignore").read_text(encoding="utf-8")


def must(cond: bool, msg: str) -> None:
    if not cond:
        print(f"FAIL: {msg}", file=sys.stderr)
        sys.exit(1)


def test_bt_hidl_bridge() -> None:
    must("/dev/hwbinder" in BTA_HIDL, "oneos_btaudio_hidl.h must speak /dev/hwbinder UAPI")
    must("vendor.samsung.hardware.bluetooth.audio@2.1::ISehBluetoothAudioProvidersFactory" in BTA_HIDL,
         "must target Samsung HIDL 2.1 factory")
    must("BC_TRANSACTION_SG" in BTA_HIDL and "BINDER_TYPE_FDA" in BTA_HIDL,
         "must use scatter-gather HIDL buffers and extract FMQ FDs via BINDER_TYPE_FDA")
    must("AParcel_writeParcelFileDescriptor" in BTA_CPP,
         "oneos_btaudio.cpp must pass FMQ FD zero-copy into AIDL MQDescriptor")
    must("--hidl" in BTA_CPP and "samsung_hidl=" in BTA_CPP,
         "oneos_btaudio.cpp must support --hidl and report samsung_hidl in --check")
    must('BT_HIDL=1' in SWITCH_SH and '[ "$BT_HIDL" = 1 ] && BT_WATCH="--hidl"' in SWITCH_SH,
         "oneos_switch.sh must start oneos_btaudio --hidl for Samsung HIDL 2.1 manifests")
    must('ISehBluetoothAudioProviders?Factory' in PREPARE_SH and 'SM8450' in PREPARE_SH,
         "guest_prepare.sh apm_a2dp must support SM8450 and HIDL 2.1 ISehBluetoothAudioProvidersFactory")
    must("hyperos_apm_farm" not in PREPARE_SH,
         "hyperos_apm_farm must NOT be mounted over /vendor/etc/audio")
    must("persist.bluetooth.disableabsvol" in PROPS_SH,
         "guest_props.sh must preserve persist.bluetooth.disableabsvol=true")
    must('pkill -9 -f "$S/oneos_btaudio"' in RETURN_SH,
         "return_to_oneui.sh must stop oneos_btaudio on return")
    must("s22u_bt_libs/" in GITIGNORE and "s22u_bt_libs.tar.gz" in GITIGNORE,
         ".gitignore must exclude proprietary s22u_bt_libs dumps")


def test_hyperos_color_helper() -> None:
    must("FileObserver" in HY_COLOR and "MOVED_TO" in HY_COLOR,
         "OneOSHyColor.java must use FileObserver (inotify) on /data/system/users/0/")
    must("Runtime.getRuntime().exec" not in HY_COLOR and "/system/bin/settings" not in HY_COLOR,
         "OneOSHyColor.java must NOT fork/exec /system/bin/settings in a polling loop")
    must("/sys/class/mdnie" not in HY_COLOR.replace("Never touches /sys/class/mdnie/*", ""),
         "OneOSHyColor.java must never touch /sys/class/mdnie/*")
    must("sf.transact(1022" in HY_COLOR and "sf.transact(1015" in HY_COLOR,
         "OneOSHyColor.java must use SurfaceFlinger transactions 1022 and 1015")
    must("applySaturation(1.0f)" in HY_COLOR and "applyMatrix(null)" in HY_COLOR,
         "OneOSHyColor.java must reset 1022=1.0f and 1015=off to release HWC")
    must("OneOSHyColor.java" in BUILD_EDM, "build_edm_stub.sh must compile OneOSHyColor.java")
    must("switcher/patches/build_edm_stub.sh" in BUILD_YML,
         "build.yml must build OneOSEdmStub.dex (including OneOSHyColor)")
    must("OneOSHyColor \\$PID" in SWITCH_SH and "miui-services.jar" in SWITCH_SH,
         "oneos_switch.sh must launch OneOSHyColor for HyperOS guests only")
    must('pkill -9 -f "OneOSHyColor"' in RETURN_SH,
         "return_to_oneui.sh must cleanly stop OneOSHyColor on return")


def main() -> None:
    test_bt_hidl_bridge()
    test_hyperos_color_helper()
    print("OK: all BT HIDL<->AIDL bridge and OneOSHyColor invariants passed")


if __name__ == "__main__":
    main()
