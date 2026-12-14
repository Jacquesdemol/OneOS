#!/usr/bin/env python3
"""
Regression tests for the OneOS guest boot failure fixes (oneui95-s948b on s-ultra-8450):
1. oneui_rtts_undeclared.py: waitForDeclaredService/waitForService -> checkService, idempotent, no-op when absent
2. ld.config.guest.txt awk logic from guest_prepare.sh: :sphal namespace links and optional CompOS skip
3. return_to_oneui.sh ip rule netId normalization + OneOS leftover rule detection
4. Script wiring assertions across oneos_switch.sh, guest_prepare.sh, guest_start.sh, guest_props.sh,
   return_to_oneui.sh, make-overlays.sh, patch-framework-camera.sh, and oneos_bpf_ringbuf.c.
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent


def find_busybox() -> str:
    for candidate in (shutil.which("busybox"), "/data/adb/ksu/bin/busybox"):
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError("busybox not found")


BB = find_busybox()


def test_rtts_patcher() -> None:
    patcher = ROOT / "switcher/patches/oneui_rtts_undeclared.py"
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        target = root / "smali_classes2/com/android/server/RttsService.smali"
        untouched = root / "smali/com/android/server/OtherService.smali"
        target.parent.mkdir(parents=True)
        untouched.parent.mkdir(parents=True)

        target.write_text(
            ".class public Lcom/android/server/RttsService;\n"
            ".super Ljava/lang/Object;\n"
            ".method public init()V\n"
            '    const-string v0, "vendor.samsung.hardware.security.rtts.ISehRealTimeToken/default"\n'
            "    invoke-static {v0}, Landroid/os/ServiceManager;->waitForDeclaredService(Ljava/lang/String;)Landroid/os/IBinder;\n"
            "    invoke-static {v0}, Landroid/os/ServiceManager;->waitForService(Ljava/lang/String;)Landroid/os/IBinder;\n"
            "    return-void\n"
            ".end method\n"
        )
        orig_other = (
            ".class public Lcom/android/server/OtherService;\n"
            ".super Ljava/lang/Object;\n"
            ".method public init()V\n"
            '    const-string v0, "other.service"\n'
            "    invoke-static {v0}, Landroid/os/ServiceManager;->waitForService(Ljava/lang/String;)Landroid/os/IBinder;\n"
            "    return-void\n"
            ".end method\n"
        )
        untouched.write_text(orig_other)

        r1 = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True, check=True)
        assert r1.stdout.strip() == "smali_classes2", f"unexpected output: {r1.stdout!r}"
        patched = target.read_text()
        assert "waitForDeclaredService" not in patched
        assert "waitForService" not in patched
        assert patched.count("ServiceManager;->checkService(") == 2
        assert untouched.read_text() == orig_other

        # Idempotent second run
        r2 = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True, check=True)
        assert r2.stdout.strip() == "", f"expected empty on second run: {r2.stdout!r}"

        # RealTimeTokenService.initialize() + TokenJniBridge wrapper guards + idempotency
        rtts_svc = root / "smali/com/android/server/RealTimeTokenService.smali"
        bridge = root / "smali/com/android/server/TokenJniBridge.smali"
        rtts_svc.parent.mkdir(parents=True, exist_ok=True)
        rtts_svc.write_text(
            ".class public final Lcom/android/server/RealTimeTokenService;\n"
            ".super Ljava/lang/Object;\n"
            ".method public final initialize()Z\n"
            "    .locals 2\n"
            "    const/4 v0, 0x1\n"
            "    return v0\n"
            ".end method\n"
        )
        bridge.write_text(
            ".class public Lcom/android/server/TokenJniBridge;\n"
            ".super Ljava/lang/Object;\n"
            ".method public final initTokenStorageWrapper()I\n"
            "    .locals 1\n"
            "    const/4 v0, 0x0\n"
            "    return v0\n"
            ".end method\n"
        )
        r3 = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True, check=True)
        assert "smali" in r3.stdout.split()
        assert "ServiceManager;->checkService(" in rtts_svc.read_text()
        assert "ServiceManager;->checkService(" in bridge.read_text()
        assert "-0x65" in bridge.read_text()
        r4 = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True, check=True)
        assert r4.stdout.strip() == ""


def test_sem_featureutil_and_sw_hotword_patchers() -> None:
    sem_patch = ROOT / "switcher/patches/oneui_sem_undeclared.py"
    fu_patch = ROOT / "switcher/patches/oneui_featureutil_missing_file.py"
    hw_patch = ROOT / "switcher/patches/guest_no_sw_hotword.py"

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        sem = root / "smali_classes6/com/android/server/SemService.smali"
        sem.parent.mkdir(parents=True, exist_ok=True)
        sem.write_text(
            ".class public final Lcom/android/server/SemService;\n"
            ".super Ljava/lang/Object;\n"
            "# direct methods\n"
            ".method private native closeSpi(I)I\n"
            ".end method\n"
            ".method private native getESEA([B)I\n"
            ".end method\n"
            ".method private native handleCCM([BI)[Ljava/lang/String;\n"
            ".end method\n"
            ".method private blacklist requestSpiUsage()Z\n"
            "    .locals 2\n"
            "    const/4 v0, 0x1\n"
            "    return v0\n"
            ".end method\n"
            ".method public declared-synchronized blacklist synchronizedCloseSpi(I)I\n"
            "    .locals 0\n"
            "    invoke-virtual {p0, p1}, Lcom/android/server/SemService;->closeSpi(I)I\n"
            "    move-result p0\n"
            "    return p0\n"
            ".end method\n"
            ".method public blacklist get_ESEA()Ljava/lang/String;\n"
            "    .locals 1\n"
            "    invoke-direct {p0, v0}, Lcom/android/server/SemService;->getESEA([B)I\n"
            "    const/4 v0, 0x0\n"
            "    return-object v0\n"
            ".end method\n"
            ".method public blacklist handle_CCM([BI)[Ljava/lang/String;\n"
            "    .locals 0\n"
            "    invoke-direct {p0, p1, p2}, Lcom/android/server/SemService;->handleCCM([BI)[Ljava/lang/String;\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(sem_patch), str(root)], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "smali_classes6"
        sem_txt = sem.read_text()
        assert "oneosHasSemHal()Z" in sem_txt
        assert "ISehSem/default" in sem_txt
        assert "    .locals 1\n" in sem_txt
        assert sem_txt.count("invoke-static {}, Lcom/android/server/SemService;->oneosHasSemHal()Z") == 4
        assert subprocess.run([sys.executable, str(sem_patch), str(root)], capture_output=True, text=True, check=True).stdout.strip() == ""

        fu = root / "smali_classes6/com/samsung/android/feature/FeatureUtil.smali"
        fu.parent.mkdir(parents=True, exist_ok=True)
        fu.write_text(
            ".class Lcom/samsung/android/feature/FeatureUtil;\n"
            ".super Ljava/lang/Object;\n"
            ".method static blacklist getSecCarrierFeature(Ljava/lang/String;Ljava/lang/String;I)Lcom/samsung/android/feature/SecCarrier;\n"
            "    .locals 5\n"
            '    const-string/jumbo v1, "files does not exist from "\n'
            "    const/4 v2, 0x0\n"
            "    const/4 v4, 0x0\n"
            "    if-nez v4, :cond_1\n\n"
            "    .line 69\n"
            "    sget-object p1, Lcom/samsung/android/feature/FeatureUtil;->LOG_TAG:Ljava/lang/String;\n\n"
            "    new-instance p2, Ljava/lang/StringBuilder;\n\n"
            "    invoke-direct {p2, v1}, Ljava/lang/StringBuilder;-><init>(Ljava/lang/String;)V\n\n"
            "    invoke-virtual {p2, p0}, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;\n\n"
            "    invoke-virtual {p2}, Ljava/lang/StringBuilder;->toString()Ljava/lang/String;\n\n"
            "    move-result-object p2\n\n"
            "    invoke-static {p1, p2}, Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;)I\n\n"
            "    return-object v2\n"
            "    :cond_1\n"
            "    return-object v2\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(fu_patch), str(root)], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "smali_classes6"
        fu_txt = fu.read_text()
        assert '"/optics/"' in fu_txt and '"/omr/"' in fu_txt
        assert subprocess.run([sys.executable, str(fu_patch), str(root)], capture_output=True, text=True, check=True).stdout.strip() == ""

        hw = root / "smali_classes2/com/android/server/voiceinteraction/VoiceInteractionManagerService$VoiceInteractionManagerServiceStub.smali"
        hw.parent.mkdir(parents=True, exist_ok=True)
        hw.write_text(
            ".class public Lcom/android/server/voiceinteraction/VoiceInteractionManagerService$VoiceInteractionManagerServiceStub;\n"
            ".super Ljava/lang/Object;\n"
            ".method public final startListeningFromMic(Landroid/media/AudioFormat;Landroid/service/voice/IMicrophoneHotwordDetectionVoiceInteractionCallback;)V\n"
            "    .locals 3\n"
            "    return-void\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(hw_patch), str(root)], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "smali_classes2"
        assert "debug.soundtrigger_middleware.use_mock_hal" in hw.read_text()
        assert subprocess.run([sys.executable, str(hw_patch), str(root)], capture_output=True, text=True, check=True).stdout.strip() == ""


def test_ld_config_awk() -> None:
    gp = (ROOT / "switcher/assets/guest_prepare.sh").read_text()
    m = re.search(
        r"    if \$BB awk '\n(FNR == 1 \{ f\+\+ \}.*?)\n' \"\$STAGE/ld\.config\.guest\.req\"",
        gp,
        re.DOTALL,
    )
    assert m, "could not extract ld.config awk program from guest_prepare.sh"
    awk_src = m.group(1)

    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        req = p / "req.txt"
        gld = p / "ld.config.txt"
        req.write_text(
            "com_android_media :sphal libfoo.so\n"
            "com_android_art libcom_android_compos_ffi_c.so\n"
        )
        gld.write_text(
            "[vendor]\n"
            "namespace.com_android_media.links = default,system\n"
            "namespace.com_android_media.link.system.shared_libs = libc.so\n"
            "namespace.sphal.isolated = false\n"
            "namespace.system.link.other.shared_libs = libfoo.so\n"
            "[system]\n"
            "namespace.com_android_media.links = default\n"
            "namespace.com_android_art.links = default\n"
        )
        res = subprocess.run(
            [BB, "awk", awk_src, str(req), str(gld), str(gld)],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "namespace.com_android_media.links = default,system,sphal" in res.stdout
        assert "namespace.com_android_media.link.sphal.allow_all_shared_libs = true" in res.stdout
        assert "no namespace provides :sphal, left out" not in res.stderr
        assert "no namespace provides libcom_android_compos_ffi_c.so, left out" not in res.stderr
        assert "optional namespace :sphal absent on host, skipped" in res.stderr
        assert "optional libcom_android_compos_ffi_c.so absent" in res.stderr


def test_return_ip_rule_norm() -> None:
    ret = (ROOT / "switcher/assets/return_to_oneui.sh").read_text()
    assert "fwmark 0x(1|5)?[0-9a-f]+\\/0x1?ffff" in ret
    assert "LEFTOVER_ONEOS_RULE" in ret

    # Simulate awk check from return_to_oneui.sh
    m = re.search(r"ip rule show 2>/dev/null \| awk '\n(.*?)\n' >", ret, re.DOTALL)
    assert m, "could not extract ip rule awk block"
    awk_src = m.group(1)

    base = (
        "0:\tfrom all lookup local\n"
        "10000:\tfrom all fwmark 0xc0000/0xd0000 lookup legacy_system\n"
        "13000:\tfrom all fwmark 0x100d8/0x1ffff iif lo lookup local_network\n"
        "16000:\tfrom all fwmark 0xd8/0xffff lookup wlan0\n"
    )
    now_ok = base.replace("0x100d8", "0x10065").replace("0xd8/0xffff", "0x65/0xffff")
    now_dirty = now_ok + "14999:\tfrom all iif lo lookup 4242\n"

    sed_norm = lambda s: re.sub(r"fwmark 0x(1|5)?[0-9a-f]+/0x1?ffff", "fwmark 0xNETID/0xMASK", s)

    r_ok = subprocess.run([BB, "awk", awk_src], input=now_ok, capture_output=True, text=True)
    assert r_ok.returncode == 0
    assert r_ok.stdout == sed_norm(base), f"diff:\n{r_ok.stdout!r}\nvs\n{sed_norm(base)!r}"

    r_dirty = subprocess.run([BB, "awk", awk_src], input=now_dirty, capture_output=True, text=True)
    assert r_dirty.returncode == 1
    assert "LEFTOVER_ONEOS_RULE" in r_dirty.stdout


def test_wired_fixes() -> None:
    sw = (ROOT / "switcher/assets/oneos_switch.sh").read_text()
    assert '-T "$SW_SINCE"' in sw
    assert "ONEOS_VERBOSE_SOUND_LOG" in sw
    assert "capture_guest_crash.sh" in sw
    assert "Watchdog:W ActivityManager:E SoundTriggerMiddlewareImpl:E" in sw
    assert "P=$(pidof surfaceflinger | awk '{print $1}')" in sw or 'P=\\$(pidof surfaceflinger' in sw
    assert "ip -o link show dev wlan0" in sw

    gp = (ROOT / "switcher/assets/guest_prepare.sh").read_text()
    # diag_host/bpf_netd_shared.txt runs AFTER array-create and uses ls -lZ
    assert gp.index("array-create") < gp.index("bpf_netd_shared.txt")
    assert "ls -lZ /sys/fs/bpf/netd_shared" in gp
    assert "bind_first_host_app" in gp
    assert "/system/priv-app/NetworkStackGoogle" in gp
    assert "$ROOTFS/system/app/CaptivePortalLoginGoogle" in gp
    assert "sysext_framework_farm" in gp
    assert "product_displayconfig_farm" in gp
    assert "/data/oneos_bin/su" in gp
    assert "guest permission payload or One UI platform present" in gp

    gs = (ROOT / "switcher/assets/guest_start.sh").read_text()
    assert 'if [ ! -f "$ADC/dalvik-cache/arm64/boot.art" ]' in gs
    assert "/data/oneos_bin" in gs

    gprops = (ROOT / "switcher/assets/guest_props.sh").read_text()
    for prop in (
        "dalvik.vm.boot-dex2oat-threads=2",
        "dalvik.vm.dex2oat-threads=2",
        "dalvik.vm.dex2oat-Xmx=512m",
        "dalvik.vm.dex2oat-minidebuginfo=false",
    ):
        assert prop in gprops

    bpf_c = (ROOT / "switcher/native/oneos_bpf_ringbuf.c").read_text()
    assert "/proc/thread-self/attr/fscreate" in bpf_c
    assert bpf_c.index("open_fscreate") < bpf_c.index("sys_bpf(BPF_OBJ_PIN")
    assert "gid = is_prog ? 0 : 3007" in bpf_c
    assert "(size_t)label_len + 1" in bpf_c
    assert "Zygote:E zygote64:W linker:F art:E" in sw
    assert "BIO_FP_SRC" in gp

    build_sh = (ROOT / "switcher/native/build.sh").read_text()
    assert "zig cc -target aarch64-linux-musl -static" in build_sh
    assert "clang -static" in build_sh

    assert "zygote|system_server" in sw
    assert "guest_crash.log" in (ROOT / "app-android/app/src/full/assets/logs/collect.list").read_text()
    assert "guest_crash.log" in (ROOT / "scripts/pull-run-logs.sh").read_text()

    assert "oneui_rtts_undeclared.py" in (ROOT / "scripts/make-overlays.sh").read_text()
    assert "guest_no_sw_hotword.py" in (ROOT / "scripts/make-overlays.sh").read_text()
    assert "oneui_rtts_undeclared.py" in (ROOT / "scripts/patch-framework-camera.sh").read_text()
    assert "oneui_sem_undeclared.py" in (ROOT / "scripts/patch-framework-camera.sh").read_text()
    assert "oneui_featureutil_missing_file.py" in (ROOT / "scripts/patch-framework-camera.sh").read_text()
    assert "placeholder /data/system/Kumiho/Kumiho.policy created" in gp
    assert "guest_storage_bridge.py" in (ROOT / "scripts/make-overlays.sh").read_text()
    assert "oneos_storaged" in gp
    assert "studio_pd_cnn.info" in gp
    assert "pet_detector_cnn.tflite" in gp
    assert "__ONEOS_RC_END__" in gp
    assert "/data/oneos_storaged --daemon" in gs
    assert "/data/oneos_storaged" in (ROOT / "switcher/assets/return_to_oneui.sh").read_text()
    for pkg_ref in (
        "scripts/deploy-phone.sh",
        "app-android/app/build.gradle.kts",
        "app-android/core/root/src/main/kotlin/com/fahadali/oneos/core/root/RootScript.kt",
        "app-android/core/root/src/main/kotlin/com/fahadali/oneos/core/root/StageStatus.kt",
        "app-android/app/src/full/assets/root/oneos_root.sh",
    ):
        assert "oneos_storaged" in (ROOT / pkg_ref).read_text(), pkg_ref


def test_storage_bridge_patcher() -> None:
    bridge = ROOT / "switcher/patches/guest_storage_bridge.py"
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        pm = root / "smali_classes2/com/android/server/pm"
        pm.mkdir(parents=True, exist_ok=True)
        inst = pm / "Installer.smali"
        inst.write_text(
            ".class public Lcom/android/server/pm/Installer;\n"
            ".method public final getAppSize(Ljava/lang/String;[Ljava/lang/String;IIII[J[Ljava/lang/String;Landroid/content/pm/PackageStats;)V\n"
            "    .locals 20\n"
            "    invoke-virtual {v0}, Lcom/android/server/pm/Installer;->checkBeforeRemote()V\n"
            "    return-void\n"
            ".end method\n"
            ".method public final getAppSizeAndFileCount(Ljava/lang/String;[Ljava/lang/String;IIII[J[Ljava/lang/String;)[J\n"
            "    .locals 16\n"
            "    invoke-virtual {v0}, Lcom/android/server/pm/Installer;->checkBeforeRemote()V\n"
            "    const/4 v0, 0x0\n"
            "    return-object v0\n"
            ".end method\n"
            ".method public final getUserSize(Ljava/lang/String;II[I[ILandroid/content/pm/PackageStats;)V\n"
            "    .locals 3\n"
            "    invoke-virtual {p0}, Lcom/android/server/pm/Installer;->checkBeforeRemote()V\n"
            "    return-void\n"
            ".end method\n"
            ".method public final getExternalSize(Ljava/lang/String;II[I)[J\n"
            "    .locals 3\n"
            "    invoke-virtual {p0}, Lcom/android/server/pm/Installer;->checkBeforeRemote()V\n"
            "    const/4 v0, 0x0\n"
            "    return-object v0\n"
            ".end method\n"
        )
        pms = pm / "PackageManagerService.smali"
        pms.write_text(
            ".class public Lcom/android/server/pm/PackageManagerService;\n"
            ".method public final clearApplicationUserDataLIF(Ljava/lang/String;Ljava/lang/String;IIZ)Z\n"
            "    .locals 4\n"
            "    invoke-virtual {p5, v2, p3, p4}, Lcom/android/server/pm/AppDataHelper;->clearAppDataLIF(Lcom/android/server/pm/pkg/AndroidPackage;II)V\n"
            "    const/4 v0, 0x1\n"
            "    return v0\n"
            ".end method\n"
        )
        lam = pm / "PackageManagerService$IPackageManagerImpl$$ExternalSyntheticLambda20.smali"
        lam.write_text(
            ".class public Lcom/android/server/pm/PackageManagerService$IPackageManagerImpl$$ExternalSyntheticLambda20;\n"
            ".method public final run()V\n"
            "    .locals 8\n"
            "    const/16 v5, 0x27\n"
            "    invoke-virtual {v0, v3, v4, v5}, Lcom/android/server/pm/AppDataHelper;->clearAppDataLIF(Lcom/android/server/pm/pkg/AndroidPackage;II)V\n"
            "    return-void\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(bridge), str(root)], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "smali_classes2"
        assert (pm / "OneOSStorageHelper.smali").is_file()
        assert "OneOSStorageHelper;->getAppSize(" in inst.read_text()
        assert "OneOSStorageHelper;->getUserSize(" in inst.read_text()
        assert "OneOSStorageHelper;->clearAppData(" in pms.read_text()
        assert "OneOSStorageHelper;->clearAppCache(" in lam.read_text()
        assert subprocess.run([sys.executable, str(bridge), str(root)], capture_output=True, text=True, check=True).stdout.strip() == ""


def test_guest_apex_overlay_patcher() -> None:
    patcher = ROOT / "switcher/patches/guest_apex_overlay.py"
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        pm = root / "smali_classes2/com/android/server/pm"
        pm.mkdir(parents=True, exist_ok=True)
        impl = pm / "ApexManager$ApexManagerImpl.smali"
        impl.write_text(
            ".class public Lcom/android/server/pm/ApexManager$ApexManagerImpl;\n"
            ".super Lcom/android/server/pm/ApexManager;\n"
            ".method public getActiveApexInfos()Ljava/util/List;\n"
            "    .locals 7\n"
            "    invoke-virtual {p0}, Lcom/android/server/pm/ApexManager$ApexManagerImpl;->waitForApexService()Landroid/apex/IApexService;\n"
            "    move-result-object v2\n"
            "    invoke-interface {v2}, Landroid/apex/IApexService;->getActivePackages()[Landroid/apex/ApexInfo;\n"
            "    move-result-object v2\n"
            "    return-object v0\n"
            ".end method\n"
            ".method public getAllApexInfos()[Landroid/apex/ApexInfo;\n"
            "    .locals 2\n"
            "    invoke-virtual {p0}, Lcom/android/server/pm/ApexManager$ApexManagerImpl;->waitForApexService()Landroid/apex/IApexService;\n"
            "    move-result-object p0\n"
            "    invoke-interface {p0}, Landroid/apex/IApexService;->getAllPackages()[Landroid/apex/ApexInfo;\n"
            "    move-result-object p0\n"
            "    return-object p0\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "smali_classes2"
        helper = pm / "OneOSGuestApex.smali"
        assert helper.is_file()
        helper_txt = helper.read_text()
        assert "/apex/oneos-guest-apexes" in helper_txt
        assert "IApexService" not in helper_txt
        impl_txt = impl.read_text()
        assert "OneOSGuestApex;->mergeActiveApexInfos([Landroid/apex/ApexInfo;)[Landroid/apex/ApexInfo;" in impl_txt
        assert "OneOSGuestApex;->mergeApexInfos([Landroid/apex/ApexInfo;)[Landroid/apex/ApexInfo;" in impl_txt
        r2 = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True, check=True)
        assert r2.stdout.strip() == ""


def test_guest_apex_linker_and_wiring() -> None:
    gp = (ROOT / "switcher/assets/guest_prepare.sh").read_text()
    assert "guest_apex_overlay" in (ROOT / "scripts/make-overlays.sh").read_text()
    assert "stage_guest_only_apexes" in gp
    assert "/apex/oneos-guest-apexes" in gp
    assert gp.index("oneos-guest-apexes") < gp.index("NfcNci")
    assert "${_ga_mod}|/system/apex/${_ga_fn}|/system/apex/${_ga_fn}|${_ga_vc}" in gp
    assert "${_ga_mod}|/apex/${_ga_mod}|" not in gp

    m = re.search(
        r"namespace\\\.com_android_nfcservices\\\..*?if \$BB awk '\n(.*?)\n' \"\$STAGE/ld\.config\.guest\.txt\"",
        gp,
        re.DOTALL,
    )
    assert m, "could not extract nfcservices ld.config awk program from guest_prepare.sh"
    awk_src = m.group(1)

    with tempfile.TemporaryDirectory() as td:
        gld = Path(td) / "ld.config.txt"
        gld.write_text(
            "[system]\n"
            "additional.namespaces = com_android_art,com_android_bt,com_android_i18n,com_android_os_statsd\n"
            "[vendor]\n"
            "additional.namespaces = com_android_art\n"
            "[unrestricted]\n"
            "additional.namespaces = com_android_art,com_android_i18n,com_android_os_statsd\n"
            "[isolated]\n"
            "additional.namespaces = com_android_art,com_android_i18n\n"
        )
        res = subprocess.run([BB, "awk", awk_src, str(gld)], capture_output=True, text=True, check=True)
        out = res.stdout
        assert out.count("namespace.com_android_nfcservices.isolated = true") == 3
        assert "namespace.com_android_nfcservices.search.paths = /apex/com.android.nfcservices/${LIB}" in out
        # [vendor] must not receive com_android_nfcservices
        vendor_block = out.split("[vendor]\n", 1)[1].split("[unrestricted]\n", 1)[0]
        assert "com_android_nfcservices" not in vendor_block

    assert "apex.libraries.config.txt" in gp
    assert "jni com_android_nfcservices libnfc_nci_jni.so" in gp

    gprops = (ROOT / "switcher/assets/guest_props.sh").read_text()
    assert "setupwizard.theme ro.setupwizard.theme" in gprops


def test_a16_infinityx_heat_and_stability() -> None:
    adb_patch = ROOT / "switcher/patches/a16_adbd_wifi_legacy.py"
    lmk_patch = ROOT / "switcher/patches/a16_lmkd_procprio.py"
    fp_patch = ROOT / "switcher/patches/guest_fp_no_virtualhal.py"
    hw_patch = ROOT / "switcher/patches/guest_no_sw_hotword.py"

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        adb = root / "smali/com/android/server/adb/AdbDebuggingManager.smali"
        adb.parent.mkdir(parents=True, exist_ok=True)
        adb.write_text(
            ".class public Lcom/android/server/adb/AdbDebuggingManager;\n"
            ".method public static wifiLifeCycleOverAdbdauthSupported()Z\n"
            "    .locals 1\n"
            "    const/4 v0, 0x1\n"
            "    return v0\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(adb_patch), str(root)], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "smali"
        assert "const/4 v0, 0x0" in adb.read_text()
        assert subprocess.run([sys.executable, str(adb_patch), str(root)], capture_output=True, text=True, check=True).stdout.strip() == ""

        pl = root / "smali/com/android/server/am/ProcessList.smali"
        pl.parent.mkdir(parents=True, exist_ok=True)
        pl.write_text(
            ".class public final Lcom/android/server/am/ProcessList;\n"
            ".method public static batchSetOomAdj(Ljava/util/ArrayList;)V\n"
            "    .locals 12\n"
            "    :cond_2\n"
            "    invoke-virtual {v2, v8}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    invoke-virtual {v2, v10}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    invoke-virtual {v2, v9}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    invoke-virtual {v2, v4}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    invoke-virtual {v2, v4}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    add-int/lit8 v6, v6, 0x1\n"
            "    :cond_4\n"
            "    invoke-static {v2, v7}, Lcom/android/server/am/ProcessList;->writeLmkd(Ljava/nio/ByteBuffer;Ljava/nio/ByteBuffer;)Z\n"
            "    return-void\n"
            ".end method\n"
            ".method public static setOomAdj(IIIZ)V\n"
            "    .locals 4\n"
            "    const/16 v2, 0x18\n"
            "    invoke-static {v2}, Ljava/nio/ByteBuffer;->allocate(I)Ljava/nio/ByteBuffer;\n"
            "    invoke-virtual {v2, p2}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    const/4 p1, 0x0\n"
            "    invoke-virtual {v2, p1}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    invoke-virtual {v2, p3}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    return-void\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(lmk_patch), str(root)], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "smali"
        pl_txt = pl.read_text()
        assert "const/16 v2, 0x14" in pl_txt
        assert "if-lez v6, :cond_oneos_empty_lmk_batch" in pl_txt
        assert pl_txt.count("invoke-virtual {v2, v4}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;") == 1
        assert subprocess.run([sys.executable, str(lmk_patch), str(root)], capture_output=True, text=True, check=True).stdout.strip() == ""

        fp = root / "smali/com/android/server/biometrics/sensors/fingerprint/FingerprintService.smali"
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(
            ".class public Lcom/android/server/biometrics/sensors/fingerprint/FingerprintService;\n"
            ".method public static getDeclaredInstances()[Ljava/lang/String;\n"
            "    .locals 4\n"
            "    const-string/jumbo v1, \"virtual\"\n"
            "    invoke-static {v0, v1}, Lcom/android/internal/util/ArrayUtils;->contains([Ljava/lang/Object;Ljava/lang/Object;)Z\n"
            "    move-result v3\n"
            "    if-nez v3, :cond_0\n"
            "    const-class v3, Ljava/lang/String;\n"
            "    :cond_0\n"
            "    return-object v0\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(fp_patch), str(root)], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "smali"
        fp_txt = fp.read_text()
        assert ".locals 5" in fp_txt
        assert "persist.sys.oneos.fp_virtual_hal" in fp_txt
        assert subprocess.run([sys.executable, str(fp_patch), str(root)], capture_output=True, text=True, check=True).stdout.strip() == ""

        hw = root / "smali_classes3/com/android/server/voiceinteraction/VoiceInteractionManagerService$VoiceInteractionManagerServiceStub.smali"
        hw.parent.mkdir(parents=True, exist_ok=True)
        hw.write_text(
            ".method public startListeningFromMic(Landroid/media/AudioFormat;Landroid/service/voice/IMicrophoneHotwordDetectionVoiceInteractionCallback;)V\n"
            "    .locals 3\n"
            "    return-void\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(hw_patch), str(root)], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "smali_classes3"
        assert "use_mock_hal" in hw.read_text()

    sw = (ROOT / "switcher/assets/oneos_switch.sh").read_text()
    assert "siop_level.orig" in sw
    assert "restore_siop()" in sw
    assert "battery/temp" in sw
    ret = (ROOT / "switcher/assets/return_to_oneui.sh").read_text()
    assert "siop_level.orig" in ret

    # Option A Camera2 AOSP/GCam enabled by default on infinityx-a16 (ONEOS_A16_CAMERA=0 opts out)
    gp = (ROOT / "switcher/assets/guest_prepare.sh").read_text()
    assert "A16_CAM_DEF=1;" in gp or "A16_CAM_DEF=1\n" in gp
    assert "[ \"$INFINITYX_A16_IMAGE\" = 1 ] && A16_CAM_DEF=0" not in gp
    gprops = (ROOT / "switcher/assets/guest_props.sh").read_text()
    assert "if [ -f \"$STAGE/a16_camera_on\" ]; then" in gprops

    # Sync'd hashes & Google Drive share wiring
    sha_val = (ROOT / "app-android/packages/infinityx-a16.guards.txt").read_text()
    assert "camera_aux_id_filter.py" in sha_val
    infx_sha = (ROOT / "app-android/packages/infinityx-a16.sha256").read_text()
    assert "SystemUI_glyph.apk" in infx_sha and "framework_patched_oneui85.jar" in infx_sha
    assert (ROOT / "app-android/core/model/src/test/resources/packages/infinityx-a16.guards.txt").read_text() == sha_val
    assert (ROOT / "app-android/core/model/src/test/resources/packages/infinityx-a16.sha256").read_text() == infx_sha

    findings_kt = (ROOT / "app-android/app/src/main/kotlin/com/fahadali/oneos/ui/FindingsActivity.kt").read_text()
    assert "shareToDrive" in findings_kt
    assert "com.google.android.apps.docs" in findings_kt


def test_coloros17_mvp_wiring():
    bpg_patch = ROOT / "switcher/patches/a16_boot_phase_attribution.py"
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        ssm_dir = root / "smali_classes2" / "com" / "android" / "server"
        ssm_dir.mkdir(parents=True, exist_ok=True)
        ssm = ssm_dir / "SystemServiceManager.smali"
        ssm.write_text(
            ".method public final startBootPhase(Landroid/content/Context;I)V\n"
            "    .locals 5\n"
            "    :goto_0\n"
            "    invoke-virtual {p1}, Landroid/util/TimingsTraceLog;->traceEnd()V\n"
            "    .line 342\n"
            "    goto :goto_0\n"
            "    :catch_0\n"
            "    move-exception p2\n"
            "    .line 348\n"
            "    new-instance v0, Ljava/lang/RuntimeException;\n"
            "    throw v0\n"
            ".end method\n"
        )
        lam = ssm_dir / "SystemServiceManager$$ExternalSyntheticLambda0.smali"
        lam.write_text(
            ".method public final run()V\n"
            "    .locals 4\n"
            "    invoke-virtual {v0, v1}, Lcom/android/server/SystemService;->onBootPhase(I)V\n"
            "    :catch_0\n"
            "    move-exception v1\n"
            "    .line 12\n"
            "    new-instance v2, Ljava/lang/RuntimeException;\n"
            "    throw v2\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(bpg_patch), str(root)], capture_output=True, text=True, check=True)
        assert "smali_classes2" in r.stdout
        guard_file = ssm_dir / "OneOSBootPhaseGuard.smali"
        assert guard_file.is_file()
        assert "OneOSBootPhaseGuard;->ignorable" in ssm.read_text()
        assert "OneOSBootPhaseGuard;->ignorable" in lam.read_text()
        # Outdated guard missing ColorOS 17 Attribution tag string should refresh cleanly in-place
        guard_file.write_text(guard_file.read_text().replace("System generic caller must set the Attribution tag", "old-string"))
        r2 = subprocess.run([sys.executable, str(bpg_patch), str(root)], capture_output=True, text=True, check=True)
        assert "smali_classes2" in r2.stdout
        assert "System generic caller must set the Attribution tag" in guard_file.read_text()

    sha_main = (ROOT / "app-android/packages/coloros17-a16.sha256").read_text()
    sha_test = (ROOT / "app-android/core/model/src/test/resources/packages/coloros17-a16.sha256").read_text()
    assert sha_main == sha_test, "coloros17-a16.sha256 out of sync with test resources"
    for req_payload in ("nfcservices_payload.img", "tzdata_payload.img", "oplus_odm_ai.tar"):
        assert req_payload in sha_main, f"missing {req_payload} in coloros17-a16.sha256"

    root_sh = (ROOT / "app-android/app/src/full/assets/root/oneos_root.sh").read_text()
    m_col = re.search(r'^SET_COLOROSEIGHT="([^"]+)"', root_sh, re.M)
    assert m_col, "SET_COLOROSEIGHT missing in oneos_root.sh"
    for req_payload in ("nfcservices_payload.img", "tzdata_payload.img", "oplus_odm_ai.tar"):
        assert req_payload in m_col.group(1).split(), f"missing {req_payload} in SET_COLOROSEIGHT"

    g_pkg = (ROOT / "packages/coloros17-a16/guards.txt").read_text()
    g_main = (ROOT / "app-android/packages/coloros17-a16.guards.txt").read_text()
    g_test = (ROOT / "app-android/core/model/src/test/resources/packages/coloros17-a16.guards.txt").read_text()
    assert g_pkg == g_main == g_test, "coloros17-a16 guards.txt out of sync"

    gp = (ROOT / "switcher/assets/guest_prepare.sh").read_text()
    for token in [
        "COLOROS_A16_IMAGE=",
        "COLOROS_MVP=",
        "OPPO AI engine: skipped (ONEOS_GUEST_ODM_AI=0)",
        "OPPO AI engine: odm/lib64/libaiboost.so staged on tmpfs overlay",
        "my_*/etc/selinux/*seapp_contexts",
        "ColorOS 17 MVP: hid",
        "ColorOS 17 MVP: cross-SDK Samsung IMS (SDK 36 -> SDK 37) disabled",
        "On ColorOS 17 (A16 host), Option A Camera2 defaults to 1 once framework_patched_oneui8.jar",
        "A16_CAM_DEF=1",
    ]:
        assert token in gp, f"missing in guest_prepare.sh: {token}"
    assert "for appname in DeviceHub VDCService OPSynergy KeKeMarket KeKePay FinShellPay Olc CrashBox;" in gp
    assert "for appname in Midas OplusMidas;" in gp

    gprops = (ROOT / "switcher/assets/guest_props.sh").read_text()
    assert "a17_coloros=1" in gprops
    assert "[ -f \"$STAGE/coloros_mvp\" ]" in gprops

    sw = (ROOT / "switcher/assets/oneos_switch.sh").read_text()
    for tag in [
        "horae", "midasd", "OplusKevent", "HansManager", "CrashBox",
        "HeatmapThread", "OplusOptimizeRUSHelper", "OplusCameraManagerGlobal", "BlurApp_1.0.52-BaseDrawable",
    ]:
        assert tag in sw, f"missing log silence tag in oneos_switch.sh: {tag}"

    ret = (ROOT / "switcher/assets/return_to_oneui.sh").read_text()
    assert "charge_watch.pid" in ret, "return_to_oneui.sh must clean up charge_watch.pid"
    assert 'pkill -9 -f "charge_watch"' in ret, "return_to_oneui.sh must kill charge_watch"

    mo = (ROOT / "scripts/make-overlays.sh").read_text()
    for token in [
        "a16_call_listener_stub.py",
        "a16_connectivity_compat.py",
        "a16_boot_phase_attribution.py",
        "tethering_connectivity_native_a17.so",
    ]:
        assert token in mo, f"missing in make-overlays.sh: {token}"

    bo = (ROOT / ".github/workflows/build-overlays.yml").read_text()
    assert "a16_host:" in bo and "coloros_mvp:" in bo

    # ColorOS 17 smali shapes: package-private adbd wifi lifecycle, ProcessList v3/v6 LMKD registers,
    # and SystemServiceManager TimingsTraceAndSlog + .local + v0 constant restore + in-class lambda.
    adb_patch = ROOT / "switcher/patches/a16_adbd_wifi_legacy.py"
    lmk_patch = ROOT / "switcher/patches/a16_lmkd_procprio.py"
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        adb = root / "smali/com/android/server/adb/AdbDebuggingManager.smali"
        adb.parent.mkdir(parents=True, exist_ok=True)
        adb.write_text(
            ".class public Lcom/android/server/adb/AdbDebuggingManager;\n"
            ".method static wifiLifeCycleOverAdbdauthSupported()Z\n"
            "    .locals 1\n"
            "    const/4 v0, 0x1\n"
            "    return v0\n"
            ".end method\n"
        )
        assert subprocess.run([sys.executable, str(adb_patch), str(root)], capture_output=True, text=True, check=True).stdout.strip() == "smali"
        assert "const/4 v0, 0x0" in adb.read_text()

        pl = root / "smali/com/android/server/am/ProcessList.smali"
        pl.parent.mkdir(parents=True, exist_ok=True)
        pl.write_text(
            ".class public final Lcom/android/server/am/ProcessList;\n"
            ".method public static batchSetOomAdj(Ljava/util/ArrayList;)V\n"
            "    .locals 11\n"
            "    :cond_2\n"
            "    invoke-virtual {v2, v7}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    .line 1647\n"
            "    invoke-virtual {v2, v9}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    .line 1648\n"
            "    invoke-virtual {v2, v8}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    .line 1649\n"
            "    const/4 v6, 0x0\n"
            "    invoke-virtual {v2, v6}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    .line 1651\n"
            "    invoke-virtual {v2, v6}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    .line 1652\n"
            "    add-int/lit8 v3, v3, 0x1\n"
            "    :cond_4\n"
            "    invoke-static {v2, v6}, Lcom/android/server/am/ProcessList;->writeLmkd(Ljava/nio/ByteBuffer;Ljava/nio/ByteBuffer;)Z\n"
            "    return-void\n"
            ".end method\n"
            ".method public static setOomAdj(IIIZ)V\n"
            "    .locals 9\n"
            "    const/16 v2, 0x18\n"
            "    invoke-static {v2}, Ljava/nio/ByteBuffer;->allocate(I)Ljava/nio/ByteBuffer;\n"
            "    invoke-virtual {v2, p2}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    const/4 v3, 0x0\n"
            "    invoke-virtual {v2, v3}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    invoke-virtual {v2, p3}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;\n"
            "    return-void\n"
            ".end method\n"
        )
        assert subprocess.run([sys.executable, str(lmk_patch), str(root)], capture_output=True, text=True, check=True).stdout.strip() == "smali"
        pl_txt = pl.read_text()
        assert "const/16 v2, 0x14" in pl_txt
        assert "if-lez v3, :cond_oneos_empty_lmk_batch" in pl_txt
        assert pl_txt.count("invoke-virtual {v2, v6}, Ljava/nio/ByteBuffer;->putInt(I)Ljava/nio/ByteBuffer;") == 1

        ssm = root / "smali/com/android/server/SystemServiceManager.smali"
        ssm.parent.mkdir(parents=True, exist_ok=True)
        ssm.write_text(
            ".method public startBootPhase(Lcom/android/server/utils/TimingsTraceAndSlog;I)V\n"
            "    .locals 11\n"
            "    const-string v0, \"OnBootPhase_\"\n"
            "    :goto_3\n"
            "    invoke-virtual {p1}, Lcom/android/server/utils/TimingsTraceAndSlog;->traceEnd()V\n"
            "    goto :goto_3\n"
            "    :catch_0\n"
            "    move-exception v0\n"
            "    .local v0, \"ex\":Ljava/lang/Exception;\n"
            "    new-instance v4, Ljava/lang/RuntimeException;\n"
            "    new-instance v6, Ljava/lang/StringBuilder;\n"
            "    throw v4\n"
            ".end method\n"
            ".method private synthetic lambda$startBootPhase$0(Lcom/android/server/SystemService;)V\n"
            "    .locals 6\n"
            "    invoke-virtual {p1, v2}, Lcom/android/server/SystemService;->onBootPhase(I)V\n"
            "    :catch_0\n"
            "    move-exception v2\n"
            "    .local v2, \"ex\":Ljava/lang/Exception;\n"
            "    new-instance v3, Ljava/lang/RuntimeException;\n"
            "    throw v3\n"
            ".end method\n"
        )
        assert "smali" in subprocess.run([sys.executable, str(bpg_patch), str(root)], capture_output=True, text=True, check=True).stdout
        ssm_txt = ssm.read_text()
        assert "const-string v0, \"OnBootPhase_\"" in ssm_txt
        assert "Lcom/android/server/utils/TimingsTraceAndSlog;->traceEnd()V" in ssm_txt
        assert ssm_txt.count("OneOSBootPhaseGuard;->ignorable") == 2

    # coloros17-a16 package set, guards, remote.txt coverage, and Snapdragon profile wiring
    import hashlib
    pkg_dir = ROOT / "packages/coloros17-a16"
    sha_txt = (ROOT / "app-android/packages/coloros17-a16.sha256").read_text()
    guards_txt = (pkg_dir / "guards.txt").read_text()
    assert (ROOT / "app-android/packages/coloros17-a16.guards.txt").read_text() == guards_txt
    assert (ROOT / "app-android/core/model/src/test/resources/packages/coloros17-a16.sha256").read_text() == sha_txt
    assert (ROOT / "app-android/core/model/src/test/resources/packages/coloros17-a16.guards.txt").read_text() == guards_txt
    remote = {
        line.split()[0]
        for line in (ROOT / "app-android/packages/remote.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    }
    sha_entries = dict(
        reversed(line.split()[:2])
        for line in sha_txt.splitlines()
        if line.strip() and not line.startswith("#")
    )
    assert len(sha_entries) == 53, f"expected 53 entries, got {len(sha_entries)}"
    for name, want_sha in sha_entries.items():
        local = pkg_dir / name
        if local.is_file():
            got = hashlib.sha256(local.read_bytes()).hexdigest()
            assert got == want_sha, f"{name} local sha mismatch"
        else:
            assert want_sha in remote, f"{name} ({want_sha}) neither local nor in remote.txt"
    guard_entries = dict(
        reversed(line.split()[:2])
        for line in guards_txt.splitlines()
        if line.strip() and not line.startswith("#")
    )
    assert set(guard_entries) == {
        "services_patched.jar", "oplus-services_patched.jar", "vold_patched",
        "service.incremental_patched.so", "framework_patched.jar",
        "framework_patched_oneui8.jar", "telephony-common_patched.jar",
        "oplus-framework_patched.jar",
    }
    for name, gsha in guard_entries.items():
        assert sha_entries[name] == gsha, f"guards.txt mismatch for {name}"

    root_sh = (ROOT / "app-android/app/src/full/assets/root/oneos_root.sh").read_text()
    assert "SET_COLOROSEIGHT=" in root_sh
    assert "framework_patched_oneui8.jar" in re.search(r'^SET_COLOROSEIGHT="([^"]+)"', root_sh, re.M).group(1).split()
    assert "coloros17-a16) echo \"$SET_COLOROSEIGHT\" ;;" in root_sh
    assert "coloros17-a16) echo coloros17-findx9u-in-1105 ;;" in root_sh
    assert "A17_ON_A16_COLOROS_PROFILES=\"e55 s-fe-8450 s-ultra-8450 s-ultra-8450-jp s-8450 m55s s-plus-8450 s-8450-jp s-8450-dcm s-ultra-8450-dcm\"" in root_sh
    assert "coloros17-a16" in (ROOT / "app-android/app/build.gradle.kts").read_text()


def test_a16_connectivity_compat_and_check_dex():
    import glob
    import zipfile

    patcher = ROOT / "switcher/patches/a16_connectivity_compat.py"
    check_dex = ROOT / "scripts/check-dex.py"

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        sdir = root / "smali"
        for sub in ("com/android/server/stats/pull", "com/android/server/net", "com/android/server/connectivity"):
            (sdir / sub).mkdir(parents=True, exist_ok=True)
        (sdir / "com/android/server/SystemServer.smali").write_text(
            ".class public Lcom/android/server/SystemServer;\n.super Ljava/lang/Object;\n"
        )
        (sdir / "com/android/server/connectivity/IpConnectivityMetrics.smali").write_text(
            ".class public Lcom/android/server/connectivity/IpConnectivityMetrics;\n.super Ljava/lang/Object;\n"
        )
        (sdir / "com/android/server/connectivity/NetdEventListenerService.smali").write_text(
            ".class public Lcom/android/server/connectivity/NetdEventListenerService;\n.super Ljava/lang/Object;\n"
        )
        (sdir / "com/android/server/net/NetworkPolicyManagerService$Dependencies.smali").write_text(
            ".class public Lcom/android/server/net/NetworkPolicyManagerService$Dependencies;\n.super Ljava/lang/Object;\n"
            ".method a(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n"
            "    .locals 1\n"
            "    invoke-virtual/range {p1 .. p6}, Landroid/app/usage/NetworkStatsManager;->querySummary(Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
            ".method b(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats$Bucket;\n"
            "    .locals 1\n"
            "    invoke-virtual/range {p1 .. p6}, Landroid/app/usage/NetworkStatsManager;->querySummaryForDevice(Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats$Bucket;\n\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
        )
        (sdir / "com/android/server/connectivity/MultipathPolicyTracker$MultipathTracker.smali").write_text(
            ".class public Lcom/android/server/connectivity/MultipathPolicyTracker$MultipathTracker;\n.super Ljava/lang/Object;\n"
            ".method a(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats$Bucket;\n"
            "    .locals 1\n"
            "    invoke-virtual/range {p1 .. p6}, Landroid/app/usage/NetworkStatsManager;->querySummaryForDevice(Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats$Bucket;\n\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
        )
        stats_smali = sdir / "com/android/server/stats/pull/StatsPullAtomService.smali"
        # ColorOS 17 shape: both tmp and res reuse v1; distinct-reg helper stays at .locals 3.
        stats_smali.write_text(
            ".class public Lcom/android/server/stats/pull/StatsPullAtomService;\n.super Ljava/lang/Object;\n"
            ".method private getUidNetworkStatsSnapshotForTransportLocked(IZ)Landroid/net/NetworkStats;\n"
            "    .locals 3\n"
            "    new-instance v1, Landroid/net/NetworkTemplate$Builder;\n\n"
            "    invoke-direct {v1}, Landroid/net/NetworkTemplate$Builder;-><init>()V\n\n"
            "    invoke-virtual {v1, p1}, Landroid/net/NetworkTemplate$Builder;->setTransportType(I)Landroid/net/NetworkTemplate$Builder;\n\n"
            "    move-result-object v1\n"
            "    invoke-virtual {v1}, Landroid/net/NetworkTemplate$Builder;->build()Landroid/net/NetworkTemplate;\n\n"
            "    move-result-object v0\n"
            "    const/4 v2, 0x0\n"
            "    return-object v2\n"
            ".end method\n"
            ".method a(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n"
            "    .locals 1\n"
            "    invoke-virtual/range {p1 .. p6}, Landroid/app/usage/NetworkStatsManager;->querySummary(Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
            ".method b(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n"
            "    .locals 1\n"
            "    invoke-virtual/range {p1 .. p6}, Landroid/app/usage/NetworkStatsManager;->queryTaggedSummary(Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
        )
        r = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "smali"
        patched = stats_smali.read_text()
        assert "    .locals 4\n" in patched, patched
        assert "    new-instance v1, Landroid/net/NetworkTemplate$Builder;\n\n    const/4 v3, 0x4\n\n    invoke-direct {v1, v3}, Landroid/net/NetworkTemplate$Builder;-><init>(I)V\n" in patched, patched
        assert "const/4 v1, 0x4" not in patched

        # Verify distinct registers (tmp=v0, res=v1) keep original .locals without bumping
        distinct_dir = root / "distinct"
        shutil.copytree(sdir, distinct_dir / "smali")
        distinct_stats = distinct_dir / "smali/com/android/server/stats/pull/StatsPullAtomService.smali"
        distinct_stats.write_text(
            ".class public Lcom/android/server/stats/pull/StatsPullAtomService;\n.super Ljava/lang/Object;\n"
            ".method private getUidNetworkStatsSnapshotForTransportLocked(IZ)Landroid/net/NetworkStats;\n"
            "    .locals 3\n"
            "    new-instance v0, Landroid/net/NetworkTemplate$Builder;\n\n"
            "    invoke-direct {v0}, Landroid/net/NetworkTemplate$Builder;-><init>()V\n\n"
            "    invoke-virtual {v0, p1}, Landroid/net/NetworkTemplate$Builder;->setTransportType(I)Landroid/net/NetworkTemplate$Builder;\n\n"
            "    move-result-object v1\n"
            "    const/4 v2, 0x0\n"
            "    return-object v2\n"
            ".end method\n"
            ".method a(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n"
            "    .locals 1\n"
            "    invoke-virtual/range {p1 .. p6}, Landroid/app/usage/NetworkStatsManager;->querySummary(Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
            ".method b(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n"
            "    .locals 1\n"
            "    invoke-virtual/range {p1 .. p6}, Landroid/app/usage/NetworkStatsManager;->queryTaggedSummary(Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
        )
        for sub in ("com/android/server/SystemServer.smali",
                    "com/android/server/connectivity/IpConnectivityMetrics.smali",
                    "com/android/server/connectivity/NetdEventListenerService.smali",
                    "com/android/server/net/NetworkPolicyManagerService$Dependencies.smali",
                    "com/android/server/connectivity/MultipathPolicyTracker$MultipathTracker.smali"):
            (distinct_dir / "smali" / sub).write_text((sdir / sub).read_text())
        # Note: copy unpatched versions of the 2 query files so they patch cleanly
        (distinct_dir / "smali/com/android/server/net/NetworkPolicyManagerService$Dependencies.smali").write_text(
            ".class public Lcom/android/server/net/NetworkPolicyManagerService$Dependencies;\n.super Ljava/lang/Object;\n"
            ".method a(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n"
            "    .locals 1\n"
            "    invoke-virtual/range {p1 .. p6}, Landroid/app/usage/NetworkStatsManager;->querySummary(Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
            ".method b(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats$Bucket;\n"
            "    .locals 1\n"
            "    invoke-virtual/range {p1 .. p6}, Landroid/app/usage/NetworkStatsManager;->querySummaryForDevice(Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats$Bucket;\n\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
        )
        (distinct_dir / "smali/com/android/server/connectivity/MultipathPolicyTracker$MultipathTracker.smali").write_text(
            ".class public Lcom/android/server/connectivity/MultipathPolicyTracker$MultipathTracker;\n.super Ljava/lang/Object;\n"
            ".method a(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats$Bucket;\n"
            "    .locals 1\n"
            "    invoke-virtual/range {p1 .. p6}, Landroid/app/usage/NetworkStatsManager;->querySummaryForDevice(Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats$Bucket;\n\n"
            "    move-result-object v0\n"
            "    return-object v0\n"
            ".end method\n"
        )
        subprocess.run([sys.executable, str(patcher), str(distinct_dir)], capture_output=True, text=True, check=True)
        dtxt = distinct_stats.read_text()
        assert "    .locals 3\n" in dtxt, dtxt
        assert "    const/4 v0, 0x4\n\n    invoke-direct {v1, v0}, Landroid/net/NetworkTemplate$Builder;-><init>(I)V\n" in dtxt, dtxt

        smali_bin = shutil.which("smali")
        dexdump_hits = sorted(glob.glob(os.path.join(os.environ.get("ANDROID_HOME", "/opt/android-sdk"), "build-tools", "*", "dexdump*")))
        dexdump_bin = os.environ.get("DEXDUMP") or (dexdump_hits[-1] if dexdump_hits else shutil.which("dexdump"))
        if smali_bin and dexdump_bin:
            good_dex = root / "good.dex"
            good_jar = root / "good.jar"
            subprocess.run([smali_bin, "a", "-o", str(good_dex), str(stats_smali)], check=True)
            with zipfile.ZipFile(good_jar, "w") as z:
                z.write(good_dex, "classes.dex")
            gr = subprocess.run([sys.executable, str(check_dex), str(good_jar)], capture_output=True, text=True)
            assert gr.returncode == 0, gr.stdout + gr.stderr

            bad_smali = root / "BadInit.smali"
            bad_smali.write_text(
                ".class public Lcom/example/BadInit;\n.super Ljava/lang/Object;\n"
                ".method public f()V\n"
                "    .locals 2\n"
                "    new-instance v1, Landroid/net/NetworkTemplate$Builder;\n"
                "    const/4 v1, 0x4\n"
                "    invoke-direct {v1, v1}, Landroid/net/NetworkTemplate$Builder;-><init>(I)V\n"
                "    return-void\n"
                ".end method\n"
            )
            bad_dex = root / "bad.dex"
            bad_jar = root / "bad.jar"
            subprocess.run([smali_bin, "a", "-o", str(bad_dex), str(bad_smali)], check=True)
            with zipfile.ZipFile(bad_jar, "w") as z:
                z.write(bad_dex, "classes.dex")
            br = subprocess.run([sys.executable, str(check_dex), str(bad_jar)], capture_output=True, text=True)
            assert br.returncode == 1, br.stdout + br.stderr
            assert "primitive const" in br.stdout


def test_oplus_soundtrigger_no_hal() -> None:
    patcher = ROOT / "switcher/patches/oplus_soundtrigger_no_hal.py"
    base_method_head = (
        ".class Lcom/android/server/soundtrigger_middleware/SoundTriggerModule;\n"
        ".super Ljava/lang/Object;\n"
        ".method private attachToHal()V\n"
        "    .locals 5\n"
        '    const-string v1, "SoundTriggerModule"\n'
        "    :goto_1\n"
        "    :try_start_0\n"
        "    nop\n"
        "    :try_end_0\n"
        "    .catch Ljava/lang/RuntimeException; {:try_start_0 .. :try_end_0} :catch_0\n"
        "    goto :goto_1\n"
        "    :catch_0\n"
        "    move-exception v0\n"
        '    .local v0, "e":Ljava/lang/RuntimeException;\n'
    )
    base_method_tail = (
        '    const-string v2, "Failed to init SoundTriggerHal."\n'
        "    invoke-static {v1, v2, v0}, Landroid/util/Log;->w(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I\n"
        "    goto :goto_1\n"
        ".end method\n"
    )
    rel = Path("smali_classes3/com/android/server/soundtrigger_middleware/SoundTriggerModule.smali")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)

        # 1. Clean ColorOS attachToHal() patches cleanly and rejects double patching
        p.write_text(base_method_head + base_method_tail)
        r1 = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True, check=True)
        assert r1.stdout.strip() == "smali_classes3", r1.stdout
        out = p.read_text()
        assert ".locals 6\n\n    const/4 v5, 0x0\n" in out
        assert "NoSuchElementException" in out
        assert '"debug.soundtrigger_middleware.use_mock_hal"' in out
        assert "add-int/lit8 v5, v5, 0x1" in out
        assert "if-le v5, v2, :oplus_soundtrigger_no_hal_retry" in out
        r2 = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True)
        assert r2.returncode != 0 and "already patched" in r2.stderr

        # 2. v1-patched tree (stripped comments, :cond_2) upgrades cleanly and refuses stripped v2 roundtrip
        p.write_text(
            base_method_head
            + "    instance-of v2, v0, Ljava/util/NoSuchElementException;\n\n"
            + "    if-eqz v2, :cond_2\n\n"
            + "    throw v0\n\n"
            + "    :cond_2\n"
            + base_method_tail
        )
        r3 = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True, check=True)
        assert r3.stdout.strip() == "smali_classes3", r3.stdout
        upgraded = p.read_text()
        assert '"debug.soundtrigger_middleware.use_mock_hal"' in upgraded
        assert ":cond_2" not in upgraded
        # Simulate apktool roundtrip stripping comments from upgraded tree
        p.write_text("\n".join(line for line in upgraded.splitlines() if not line.strip().startswith("#")) + "\n")
        r4 = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True)
        assert r4.returncode != 0 and "already patched" in r4.stderr

        # 3. AOSP (no OPPO retry message) is a no-op
        aosp = (
            ".class Lcom/android/server/soundtrigger_middleware/SoundTriggerModule;\n"
            ".super Ljava/lang/Object;\n"
            ".method private attachToHal()V\n"
            "    .locals 1\n"
            "    return-void\n"
            ".end method\n"
        )
        p.write_text(aosp)
        r5 = subprocess.run([sys.executable, str(patcher), str(root)], capture_output=True, text=True, check=True)
        assert r5.stdout.strip() == ""
        assert p.read_text() == aosp


def main() -> int:
    tests = [
        test_rtts_patcher,
        test_sem_featureutil_and_sw_hotword_patchers,
        test_storage_bridge_patcher,
        test_guest_apex_overlay_patcher,
        test_guest_apex_linker_and_wiring,
        test_ld_config_awk,
        test_return_ip_rule_norm,
        test_wired_fixes,
        test_a16_infinityx_heat_and_stability,
        test_coloros17_mvp_wiring,
        test_a16_connectivity_compat_and_check_dex,
        test_oplus_soundtrigger_no_hal,
    ]
    for fn in tests:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"ALL {len(tests)} BOOT FIX TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
