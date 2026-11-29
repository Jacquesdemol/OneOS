#!/usr/bin/env python3
"""
guest_fp_no_virtualhal: stop FingerprintService from injecting fake "virtual" AIDL HAL.

Android 17 (Infinity-X) FingerprintService.getDeclaredInstances() unconditionally appends
"virtual" to ServiceManager.getDeclaredInstances(IFingerprint.DESCRIPTOR). On hosts using
HIDL or Samsung fingerprint (0 AIDL IFingerprint instances), this leaves "virtual" as the
sole entry, bypassing isFingerprintVirtualEnabled() and hanging a system_server binder thread
in ServiceManager.waitForService("android.hardware.biometrics.fingerprint.virtualhal.IVirtualHal/virtual")
(waking every 1s with 4k+ log lines per session).

Guarding the "virtual" append behind SystemProperties.getBoolean("persist.sys.oneos.fp_virtual_hal", false)
eliminates the waitForService hang while keeping an opt-in override for testing.

Usage: guest_fp_no_virtualhal.py <apktool -r dir>
"""
from pathlib import Path
import re
import sys

TARGET_SUFFIX = "/com/android/server/biometrics/sensors/fingerprint/FingerprintService.smali"
MARK = "    # OneOS: gate virtual FP HAL on persist.sys.oneos.fp_virtual_hal (guest_fp_no_virtualhal.py)"

METHOD_RE = re.compile(
    r"(\.method public static getDeclaredInstances\(\)\[Ljava/lang/String;\n"
    r"    \.locals (\d+)\n"
    r".*?"
    r"    const-string/jumbo v1, \"virtual\"\n+"
    r"    invoke-static \{v0, v1\}, Lcom/android/internal/util/ArrayUtils;->contains\(\[Ljava/lang/Object;Ljava/lang/Object;\)Z\n+"
    r"    move-result v3\n+"
    r"    if-nez v3, :(cond_\w+)\n+)"
    r"((?:\s+\.line \d+\n+)?"
    r"    const-class v3, Ljava/lang/String;\n)",
    re.S,
)


def patch_fingerprint_service(path: Path) -> bool:
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    if MARK in text:
        return False
    if 'const-string/jumbo v1, "virtual"' not in text:
        return False

    m = METHOD_RE.search(text)
    if not m:
        sys.exit("guest_fp_no_virtualhal: unexpected getDeclaredInstances() smali shape")

    locals_cnt = int(m.group(2))
    header = m.group(1)
    if locals_cnt < 5:
        header = header.replace(f"    .locals {locals_cnt}\n", "    .locals 5\n", 1)

    cond_label = m.group(3)
    guard = (
        f"{MARK}\n"
        '    const-string/jumbo v4, "persist.sys.oneos.fp_virtual_hal"\n\n'
        "    const/4 v3, 0x0\n\n"
        "    invoke-static {v4, v3}, Landroid/os/SystemProperties;->getBoolean(Ljava/lang/String;Z)Z\n\n"
        "    move-result v3\n\n"
        f"    if-eqz v3, :{cond_label}\n\n"
    )

    text = text[:m.start()] + header + guard + m.group(4) + text[m.end():]
    path.write_text(text, encoding="utf-8", errors="surrogateescape")
    return True


def main() -> int:
    if len(sys.argv) != 2:
        sys.exit("usage: guest_fp_no_virtualhal.py <apktool -r dir>")
    root = Path(sys.argv[1])
    if not root.is_dir():
        sys.exit(f"guest_fp_no_virtualhal: {root} is not a directory")

    changed_dirs = []
    for smali in sorted(root.rglob("FingerprintService.smali")):
        rel = smali.relative_to(root)
        if rel.as_posix().endswith(TARGET_SUFFIX):
            if patch_fingerprint_service(smali):
                top = rel.parts[0]
                if top not in changed_dirs:
                    changed_dirs.append(top)

    if changed_dirs:
        print(" ".join(changed_dirs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
