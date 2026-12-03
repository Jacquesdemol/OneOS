#!/usr/bin/env python3
"""One UI 9.5 on One UI 8 (set oneui95-a16 r6, oneui8test12): a boot phase that only trips Android 17's attribution check.

On a One UI 8 phone the guest keeps One UI's Android 16 tethering module and takes the image's Android 17
Bluetooth module. At boot phase 1000 the module's NearbyService (ConnectivityServiceInitializer.onBootPhase)
turns BLE scanning on from system_server's own context (DiscoveryProviderManagerLegacy.setBleScanEnabled ->
BluetoothAdapter.enableBLE); Android 17's Bluetooth service refuses a system caller without an attribution
tag ("Missing attribution tag for system component", ServerBinder.getCallerIdentity), and SystemServiceManager
turned that into "Failed to boot service" and a dead system_server (S22 Ultra 64adde45 and be9fe22e). Both of its
boot-phase catches (the direct one in startBootPhase and the init thread pool's lambda) now log and go on when
that is the exception (anywhere in its cause chain); every other exception is thrown as before.

    a16_boot_phase_attribution.py <decoded services.jar dir>   -> prints the smali dirs it changed
"""
import os
import sys

GUARD_REL = "com/android/server/OneOSBootPhaseGuard.smali"
GUARD = """.class public final Lcom/android/server/OneOSBootPhaseGuard;
.super Ljava/lang/Object;
.source "OneOS a16_boot_phase_attribution"


# direct methods
.method public static ignorable(Ljava/lang/Throwable;)Z
    .registers 4

    move-object v0, p0

    :loop
    if-eqz v0, :no

    instance-of v1, v0, Ljava/lang/IllegalArgumentException;

    if-eqz v1, :next

    invoke-virtual {v0}, Ljava/lang/Throwable;->getMessage()Ljava/lang/String;

    move-result-object v1

    if-eqz v1, :next

    const-string v2, "Missing attribution tag for system component"

    invoke-virtual {v1, v2}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z

    move-result v2

    if-nez v2, :yes

    const-string v2, "System generic caller must set the Attribution tag"

    invoke-virtual {v1, v2}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z

    move-result v2

    if-eqz v2, :next

    :yes
    const-string v1, "OneOS"

    const-string v2, "onBootPhase: an Android 16 module called an Android 17 service without an attribution tag; ignored (A17 on A16)"

    invoke-static {v1, v2, p0}, Landroid/util/Slog;->e(Ljava/lang/String;Ljava/lang/String;Ljava/lang/Throwable;)I

    const/4 v1, 0x1

    return v1

    :next
    invoke-virtual {v0}, Ljava/lang/Throwable;->getCause()Ljava/lang/Throwable;

    move-result-object v0

    goto :loop

    :no
    const/4 v1, 0x0

    return v1
.end method
"""

SSM_REL = "com/android/server/SystemServiceManager.smali"
SSM_OLD = """    :catch_0
    move-exception p2

    const-string v0, "ISRB_BOOT"
"""
SSM_NEW = """    :catch_0
    move-exception p2

    invoke-static {p2}, Lcom/android/server/OneOSBootPhaseGuard;->ignorable(Ljava/lang/Throwable;)Z

    move-result v0

    if-eqz v0, :oneos_bpg_sync

    invoke-virtual {p1}, Landroid/util/TimingsTraceLog;->traceEnd()V

    iget p2, p0, Lcom/android/server/SystemServiceManager;->mCurrentPhase:I

    goto :goto_3

    :oneos_bpg_sync
    const-string v0, "ISRB_BOOT"
"""
LAMBDA_REL = "com/android/server/SystemServiceManager$$ExternalSyntheticLambda2.smali"
LAMBDA_OLD = """    :catch_0
    move-exception v1

    new-instance v2, Ljava/lang/RuntimeException;
"""
LAMBDA_NEW = """    :catch_0
    move-exception v1

    invoke-static {v1}, Lcom/android/server/OneOSBootPhaseGuard;->ignorable(Ljava/lang/Throwable;)Z

    move-result v2

    if-eqz v2, :oneos_bpg_async

    return-void

    :oneos_bpg_async
    new-instance v2, Ljava/lang/RuntimeException;
"""


AOSP_SSM_OLD = """    :catch_0
    move-exception p2

    .line 331
    new-instance v0, Ljava/lang/RuntimeException;
"""
AOSP_SSM_NEW = """    :catch_0
    move-exception p2

    invoke-static {p2}, Lcom/android/server/OneOSBootPhaseGuard;->ignorable(Ljava/lang/Throwable;)Z

    move-result v7

    if-eqz v7, :oneos_bpg_sync

    invoke-virtual {p1}, Landroid/util/TimingsTraceLog;->traceEnd()V

    iget p2, p0, Lcom/android/server/SystemServiceManager;->mCurrentPhase:I

    goto :goto_1

    :oneos_bpg_sync
    .line 331
    new-instance v0, Ljava/lang/RuntimeException;
"""


def find(root, rel):
    hits = [d for d in sorted(os.listdir(root)) if d.startswith("smali") and os.path.isfile(os.path.join(root, d, rel))]
    if len(hits) != 1:
        sys.exit(f"a16_boot_phase_attribution: {rel} in {hits}")
    return hits[0]


def patch(root, rel, old, new, must):
    d = find(root, rel)
    p = os.path.join(root, d, rel)
    s = open(p).read()
    if "OneOSBootPhaseGuard" in s:
        sys.exit(f"a16_boot_phase_attribution: {rel} already patched")
    if s.count(old) != 1 or must not in s:
        sys.exit(f"a16_boot_phase_attribution: {rel}: the catch is not in the expected form ({s.count(old)} matches)")
    open(p, "w").write(s.replace(old, new))
    return d


def patch_aosp_or_oem_ssm(ssm_path, ssm_text):
    import re
    if "OneOSBootPhaseGuard" in ssm_text:
        sys.exit(f"a16_boot_phase_attribution: {SSM_REL} already patched")
    if ssm_text.count(AOSP_SSM_OLD) == 1 and ".method public startBootPhase(" in ssm_text:
        open(ssm_path, "w").write(ssm_text.replace(AOSP_SSM_OLD, AOSP_SSM_NEW))
        return
    m_method = re.search(
        r"(\.method public (?:final )?startBootPhase\([^\n]*\n.*?\.end method)",
        ssm_text,
        re.S,
    )
    if not m_method:
        sys.exit(f"a16_boot_phase_attribution: {SSM_REL}: startBootPhase method not found")
    body = m_method.group(1)
    # Identify the loop continue label and trace class from traceEnd() following startBootPhase loop
    m_loop = re.search(
        r"invoke-virtual \{p1\}, (L(?:android/util/TimingsTraceLog|com/android/server/utils/TimingsTraceAndSlog);)->traceEnd\(\)V\s+"
        r"(?:\.line \d+\s+)?"
        r"(?:\.end local [^\n]+\n\s+)*"
        r"goto (:(?:goto|cond)_\w+)\b",
        body,
    )
    m_catch = re.search(
        r"(    :catch_\w+\n    move-exception (?P<exc>[pv]\d+)\n+)"
        r"((?:\s+\.(?:line \d+|local [pv]\d+, [^\n]+)\n+)*"
        r"    new-instance (?P<rt>[pv]\d+), Ljava/lang/RuntimeException;\n+"
        r"(?:(?:\s+\.line \d+\n+)*    new-instance (?P<sb>[pv]\d+), Ljava/lang/StringBuilder;\n)?)",
        body,
    )
    if not m_loop or not m_catch:
        sys.exit(f"a16_boot_phase_attribution: {SSM_REL}: the catch is not in the expected form")
    trace_cls = m_loop.group(1)
    loop_lbl = m_loop.group(2)
    exc_reg = m_catch.group("exc")
    sb_reg = m_catch.group("sb")
    if sb_reg and sb_reg != exc_reg:
        tmp_reg = sb_reg
    else:
        tmp_reg = "v0" if exc_reg != "v0" else "v1"
    # If move-exception overwrote a constant string held in exc_reg before loop_lbl, restore it before goto loop_lbl.
    restore = ""
    m_const = re.search(rf'    const-string {re.escape(exc_reg)}, "([^"]*)"\n', body[:m_loop.start()])
    if m_const:
        restore = f'    const-string {exc_reg}, "{m_const.group(1)}"\n\n'
    guard_insert = (
        f"    invoke-static {{{exc_reg}}}, Lcom/android/server/OneOSBootPhaseGuard;->ignorable(Ljava/lang/Throwable;)Z\n\n"
        f"    move-result {tmp_reg}\n\n"
        f"    if-eqz {tmp_reg}, :oneos_bpg_sync\n\n"
        f"    invoke-virtual {{p1}}, {trace_cls}->traceEnd()V\n\n"
        f"    iget {exc_reg}, p0, Lcom/android/server/SystemServiceManager;->mCurrentPhase:I\n\n"
        f"{restore}"
        f"    goto {loop_lbl}\n\n"
        f"    :oneos_bpg_sync\n"
    )
    new_body = body[:m_catch.end(1)] + guard_insert + body[m_catch.start(3):]
    ssm_text = ssm_text[:m_method.start(1)] + new_body + ssm_text[m_method.end(1):]
    # Also patch in-class D8 lambda methods (e.g. ColorOS 17 lambda$startBootPhase$0) calling onBootPhase(I)V
    def _patch_async(m_lambda):
        lbody = m_lambda.group(1)
        if "SystemService;->onBootPhase(I)V" not in lbody:
            return lbody
        mc = re.search(
            r"(    :catch_\w+\n    move-exception (?P<exc>[pv]\d+)\n+)"
            r"((?:\s+\.(?:line \d+|local [pv]\d+, [^\n]+)\n+)*"
            r"    new-instance (?P<rt>[pv]\d+), Ljava/lang/RuntimeException;\n)",
            lbody,
        )
        if not mc:
            sys.exit(f"a16_boot_phase_attribution: unexpected async onBootPhase in {SSM_REL}")
        return (
            lbody[:mc.end(1)]
            + f"    invoke-static {{{mc.group('exc')}}}, Lcom/android/server/OneOSBootPhaseGuard;->ignorable(Ljava/lang/Throwable;)Z\n\n"
            + f"    move-result {mc.group('rt')}\n\n"
            + f"    if-eqz {mc.group('rt')}, :oneos_bpg_async\n\n"
            + "    return-void\n\n"
            + "    :oneos_bpg_async\n"
            + lbody[mc.start(3):]
        )
    ssm_text = re.sub(
        r"(\.method[^\n]*lambda\$startBootPhase[^\n]*\n.*?\.end method)",
        _patch_async,
        ssm_text,
        flags=re.S,
    )
    open(ssm_path, "w").write(ssm_text)


def main():
    root = sys.argv[1]
    home = find(root, SSM_REL)
    ssm_path = os.path.join(root, home, SSM_REL)
    ssm_text = open(ssm_path).read()
    if "OneOSBootPhaseGuard" in ssm_text:
        gp = os.path.join(root, find(root, GUARD_REL), GUARD_REL)
        cur = open(gp).read()
        if "System generic caller must set the Attribution tag" in cur:
            sys.exit(f"a16_boot_phase_attribution: {SSM_REL} already patched")
        with open(gp, "w") as f:
            f.write(GUARD)
        print(find(root, GUARD_REL))
        return
    if "ISRB_BOOT" in ssm_text:
        dirs = {patch(root, SSM_REL, SSM_OLD, SSM_NEW, ".method public final startBootPhase("),
                patch(root, LAMBDA_REL, LAMBDA_OLD, LAMBDA_NEW, "SystemService;->onBootPhase(I)V")}
    else:
        import re
        patch_aosp_or_oem_ssm(ssm_path, ssm_text)
        dirs = {home}
        ssm_dir = os.path.dirname(ssm_path)
        for fn in sorted(os.listdir(ssm_dir)):
            if fn.startswith("SystemServiceManager$$ExternalSyntheticLambda") and fn.endswith(".smali"):
                lp = os.path.join(ssm_dir, fn)
                ltxt = open(lp).read()
                if "SystemService;->onBootPhase(I)V" in ltxt:
                    m_c = re.search(
                        r"(    :catch_\w+\n    move-exception (?P<exc>[pv]\d+)\n+)"
                        r"((?:\s+\.(?:line \d+|local [pv]\d+, [^\n]+)\n+)*"
                        r"    new-instance (?P<rt>[pv]\d+), Ljava/lang/RuntimeException;\n)",
                        ltxt,
                    )
                    if not m_c:
                        sys.exit(f"a16_boot_phase_attribution: unexpected async onBootPhase in {fn}")
                    exc_reg = m_c.group("exc")
                    rt_reg = m_c.group("rt")
                    ins = (
                        f"    invoke-static {{{exc_reg}}}, Lcom/android/server/OneOSBootPhaseGuard;->ignorable(Ljava/lang/Throwable;)Z\n\n"
                        f"    move-result {rt_reg}\n\n"
                        f"    if-eqz {rt_reg}, :oneos_bpg_async\n\n"
                        f"    return-void\n\n"
                        f"    :oneos_bpg_async\n"
                    )
                    open(lp, "w").write(ltxt[:m_c.end(1)] + ins + ltxt[m_c.start(3):])
                    dirs.add(home)
    gp = os.path.join(root, home, GUARD_REL)
    if os.path.exists(gp):
        sys.exit("a16_boot_phase_attribution: OneOSBootPhaseGuard already there")
    with open(gp, "w") as f:
        f.write(GUARD)
    dirs.add(home)
    print("\n".join(sorted(dirs)))


if __name__ == "__main__":
    main()

