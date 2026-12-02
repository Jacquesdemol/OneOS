#!/usr/bin/env python3
"""
a16_adbd_wifi_legacy: disable Android 17 adbdauth W0/W1 Wi-Fi ADB lifecycle packets on A16 hosts.

Android 17 AdbDebuggingManager.wifiLifeCycleOverAdbdauthSupported() returns true, causing
system_server to send "W1"/"W0" packets over /dev/socket/adbd. An Android 16 (One UI 8)
host adbd rejects W0/W1 ("adbd_auth: unhandled packet: W0") and closes the socket, putting
AdbDebuggingThread into a zero-delay Broken pipe / reconnect loop (~200x/s, 220k+ log lines,
logd > 100% CPU) even when adb_wifi_enabled is 0.

Patching wifiLifeCycleOverAdbdauthSupported()Z to return false (0) selects Android 16's
legacy persist.adb.tls_server.enable path and eliminates the adbd_auth loop.

Usage: a16_adbd_wifi_legacy.py <apktool -r dir>
"""
from pathlib import Path
import re
import sys

TARGET_SUFFIX = "/com/android/server/adb/AdbDebuggingManager.smali"
MARK = "    # OneOS: use legacy tls_server prop on A16 host adbd (a16_adbd_wifi_legacy.py)"
METHOD_RE = re.compile(
    r"^\.method (?:(?:public|private|protected) )?static wifiLifeCycleOverAdbdauthSupported\(\)Z\s*$"
)


def patch_adb_manager(path: Path) -> bool:
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    if MARK in text:
        return False

    lines = text.splitlines(keepends=True)
    changed = False
    i = 0
    while i < len(lines):
        if METHOD_RE.match(lines[i].strip()):
            j = i + 1
            while j < len(lines) and not lines[j].startswith(".end method"):
                j += 1
            if j >= len(lines):
                sys.exit("a16_adbd_wifi_legacy: unterminated wifiLifeCycleOverAdbdauthSupported()")
            replacement = [
                lines[i],
                "    .locals 1\n",
                "\n",
                f"{MARK}\n",
                "    const/4 v0, 0x0\n",
                "\n",
                "    return v0\n",
                lines[j],
            ]
            lines[i:j + 1] = replacement
            changed = True
            break
        i += 1

    if not changed:
        return False
    path.write_text("".join(lines), encoding="utf-8", errors="surrogateescape")
    return True


def main() -> int:
    if len(sys.argv) != 2:
        sys.exit("usage: a16_adbd_wifi_legacy.py <apktool -r dir>")
    root = Path(sys.argv[1])
    if not root.is_dir():
        sys.exit(f"a16_adbd_wifi_legacy: {root} is not a directory")

    changed_dirs = []
    for smali in sorted(root.rglob("AdbDebuggingManager.smali")):
        rel = smali.relative_to(root)
        if rel.as_posix().endswith(TARGET_SUFFIX):
            if patch_adb_manager(smali):
                top = rel.parts[0]
                if top not in changed_dirs:
                    changed_dirs.append(top)

    if changed_dirs:
        print(" ".join(changed_dirs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
