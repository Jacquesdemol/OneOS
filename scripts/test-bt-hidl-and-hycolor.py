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
    must('BT_HIDL=1' in SWITCH_SH and 'BT_WATCH="--hidl --watch-replacements"' in SWITCH_SH,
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
    # RF-09 critical wire-protocol invariants
    must("rep.kernelBuf = tr.data.ptr.buffer;" in BTA_HIDL and "HwReply::~HwReply()" in BTA_HIDL,
         "oneos_btaudio_hidl.h must defer BC_FREE_BUFFER until ~HwReply() so acquireHandle runs first")
    must("kHwTxInterfaceDescriptor = 2561360039u" in BTA_HIDL,
         "oneos_btaudio_hidl.h must use standard HIDL DESCRIPTOR_TRANSACTION (2561360039u)")
    must("mapAidlStatusToHidl" in BTA_HIDL and "mapAidlStatusToHidl(status)" in BTA_CPP,
         "streamStarted/streamSuspended must map AIDL BluetoothAudioStatus -> HIDL SehStatus")
    must("case 1: {  // sehStartStream -> AIDL startStream (tx 2)" in BTA_HIDL and
         "callAidlSimple(FIRST_CALL_TRANSACTION + 1, true)" in BTA_HIDL and
         "callAidlSimple(FIRST_CALL_TRANSACTION + 3, false)" in BTA_HIDL and
         "callAidlSimple(FIRST_CALL_TRANSACTION + 2, false)" in BTA_HIDL and
         "AIBinder_transact(aosp, FIRST_CALL_TRANSACTION + 0" in BTA_HIDL,
         "ISehBluetoothAudioPort callbacks must map to AIDL IBluetoothAudioPort tx 2/4/3/1")
    must("if (sessionType == 2)" in BTA_CPP and "placeholder" in BTA_CPP,
         "oneos_btaudio.cpp must return a placeholder provider for sessionType == 2 (One UI 9.5)")
    must("AParcel_writeInt32(out, 1);  // non-null ParcelFileDescriptor" not in BTA_CPP,
         "MQDescriptor must not write an extra non-null int32 before AParcel_writeParcelFileDescriptor")
    must("rep.bufs[0].size() < 32" in BTA_HIDL,
         "parseMqDesc must accept 32-byte MQDescriptorHidl wire buffers")
    must("sku_bt_policy.xml" in PREPARE_SH and "remount,ro,bind" in PREPARE_SH,
         "guest_prepare.sh must provide single-file RO bind fallback for HyperOS BT A2DP")
    bt_diag = ROOT / "switcher/assets/bt_diag.sh"
    bt_study = ROOT / "docs/BLUETOOTH_STUDY.md"
    must(bt_diag.is_file(), "switcher/assets/bt_diag.sh must exist (RF-09)")
    must(bt_study.is_file() and "Camada 1" in bt_study.read_text(encoding="utf-8") and
         "Camada 5" in bt_study.read_text(encoding="utf-8"),
         "docs/BLUETOOTH_STUDY.md must document all 5 Bluetooth layers (RF-09)")
    bg = (ROOT / "app-android/app/build.gradle.kts").read_text(encoding="utf-8")
    rs = (ROOT / "app-android/core/root/src/main/kotlin/com/fahadali/oneos/core/root/RootScript.kt").read_text(encoding="utf-8")
    ro = (ROOT / "app-android/app/src/full/assets/root/oneos_root.sh").read_text(encoding="utf-8")
    must("bt_diag.sh" in bg and "bt_diag.sh" in rs and "bt_diag.sh" in ro,
         "bt_diag.sh must be registered in build.gradle.kts, RootScript.kt, and oneos_root.sh")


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


def test_android17_bt_disable_policy() -> None:
    import subprocess
    import tempfile

    must('ONEOS_GUEST_BT_DISABLE' in SWITCH_SH and 'GUEST_BT_DISABLED=0' in SWITCH_SH,
         "oneos_switch.sh must compute GUEST_BT_DISABLED with ONEOS_GUEST_BT_DISABLE override")
    must('BT_WHY="off (Android 17 non-HyperOS/non-OneUI guest' in SWITCH_SH,
         "oneos_switch.sh must skip oneos_btaudio bridge when GUEST_BT_DISABLED=1")
    must('bluetooth_manager disable' in SWITCH_SH and 'ble_scan_always_enabled 0' in SWITCH_SH,
         "oneos_switch.sh UIA must disable bluetooth_manager and BLE scanning when GUEST_BT_DISABLED=1")
    must('guest_bt_disabled' in PROPS_SH,
         "guest_props.sh must respect guest_bt_disabled marker")
    start_sh = (ROOT / "switcher/assets/guest_start.sh").read_text(encoding="utf-8")
    must(start_sh.count("oneos_guest_bt_disabled") >= 3,
         "guest_start.sh must skip l_a2dp_format, oneos_a2dp_watch, and MTK BT recover when BT is disabled")
    must("$S/guest_bt_disabled" in RETURN_SH,
         "return_to_oneui.sh must remove guest_bt_disabled marker on return")

    # Verify the exact shell decision snippet across the 5-case matrix.
    start_marker = "_bt_sdk=$(sed -n 's/^ro\\.build\\.version\\.sdk=//p'"
    end_marker = 'rm -f "$STAGE/guest_bt_disabled"'
    s_idx = SWITCH_SH.index(start_marker)
    e_idx = SWITCH_SH.index(end_marker, s_idx)
    snippet = SWITCH_SH[s_idx:e_idx]

    cases = [
        ("a17_hyperos", "ro.build.version.sdk=37\nro.build.version.release=17\n", True, "auto", "0"),
        ("a17_oneui", "ro.build.version.sdk=37\nro.build.version.oneui=90500\n", False, "auto", "0"),
        ("a17_coloros", "ro.build.version.sdk=37\nro.build.version.release=17\n", False, "auto", "1"),
        ("a17_rel_only", "ro.build.version.release=17\n", False, "auto", "1"),
        ("a16_other", "ro.build.version.sdk=36\nro.build.version.release=16\n", False, "auto", "0"),
        ("a17_opt_in", "ro.build.version.sdk=37\nro.build.version.release=17\n", False, "0", "0"),
        ("a16_force_off", "ro.build.version.sdk=36\nro.build.version.release=16\n", False, "1", "1"),
    ]
    with tempfile.TemporaryDirectory() as td:
        for name, prop_txt, has_miui, override, expected in cases:
            stage = Path(td) / name
            (stage / "rootfs/system").mkdir(parents=True)
            (stage / "rootfs/system/build.prop").write_text(prop_txt, encoding="utf-8")
            if has_miui:
                (stage / "rootfs/system_ext/framework").mkdir(parents=True)
                (stage / "rootfs/system_ext/framework/miui-services.jar").write_bytes(b"")
            script = f'STAGE="{stage}"\nONEOS_GUEST_BT_DISABLE="{override}"\n{snippet}\necho "$GUEST_BT_DISABLED"\n'
            res = subprocess.run(["sh", "-c", script], check=True, capture_output=True, text=True)
            got = res.stdout.strip()
            must(got == expected, f"BT policy case {name}: expected {expected}, got {got}")


def main() -> None:
    test_bt_hidl_bridge()
    test_hyperos_color_helper()
    test_android17_bt_disable_policy()
    print("OK: all BT HIDL<->AIDL bridge, OneOSHyColor, and Android 17 BT-disable invariants passed")


if __name__ == "__main__":
    main()
