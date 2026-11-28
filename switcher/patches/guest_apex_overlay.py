#!/usr/bin/env python3
"""Smali patcher: merge guest-only APEX infos into ApexManagerImpl.

Android-on-Android guests mount extra APEX payloads (such as telephonycore,
nfcservices, npumanager, webapp) at /apex/com.android.* that host apexd does not
manage and therefore omits from IApexService.getAllPackages()/getActivePackages().
This patcher injects a lightweight reader class OneOSGuestApex in the same
dex as ApexManager$ApexManagerImpl that merges entries from
/apex/oneos-guest-apexes without touching IApexService references.

Usage: guest_apex_overlay.py <decoded-services-dir>
Prints the modified smali* directory name (e.g. "smali_classes2") on change.
"""
import re
import sys
from pathlib import Path

MARKER = '"/apex/oneos-guest-apexes"'
HELPER_REL = Path("com/android/server/pm/OneOSGuestApex.smali")
TARGET_REL = Path("com/android/server/pm/ApexManager$ApexManagerImpl.smali")

HELPER_SMALI = """.class public final Lcom/android/server/pm/OneOSGuestApex;
.super Ljava/lang/Object;

.field private static final OVERLAY_LIST:Ljava/lang/String; = "/apex/oneos-guest-apexes"


.method public constructor <init>()V
    .locals 0

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method

.method private static parseVersion(Ljava/lang/String;)J
    .locals 2

    :try_start_0
    invoke-static {p0}, Ljava/lang/Long;->parseLong(Ljava/lang/String;)J

    move-result-wide v0
    :try_end_0
    .catch Ljava/lang/NumberFormatException; {:try_start_0 .. :try_end_0} :catch_0

    return-wide v0

    :catch_0
    move-exception v0

    const-wide/16 v0, -0x1

    return-wide v0
.end method

.method private static hasActiveModule([Landroid/apex/ApexInfo;Ljava/lang/String;)Z
    .locals 4

    if-eqz p0, :no_match

    array-length v0, p0

    const/4 v1, 0x0

    :loop
    if-ge v1, v0, :no_match

    aget-object v2, p0, v1

    if-eqz v2, :next

    iget-boolean v3, v2, Landroid/apex/ApexInfo;->isActive:Z

    if-eqz v3, :next

    iget-object v3, v2, Landroid/apex/ApexInfo;->moduleName:Ljava/lang/String;

    invoke-virtual {p1, v3}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result v3

    if-eqz v3, :next

    const/4 v0, 0x1

    return v0

    :next
    add-int/lit8 v1, v1, 0x1

    goto :loop

    :no_match
    const/4 v0, 0x0

    return v0
.end method

.method public static mergeApexInfos([Landroid/apex/ApexInfo;)[Landroid/apex/ApexInfo;
    .locals 14

    if-nez p0, :have_host

    const/4 v0, 0x0

    new-array p0, v0, [Landroid/apex/ApexInfo;

    :have_host
    new-instance v0, Ljava/io/File;

    const-string v1, "/apex/oneos-guest-apexes"

    invoke-direct {v0, v1}, Ljava/io/File;-><init>(Ljava/lang/String;)V

    invoke-virtual {v0}, Ljava/io/File;->isFile()Z

    move-result v1

    if-nez v1, :read_list

    return-object p0

    :read_list
    new-instance v2, Ljava/util/ArrayList;

    invoke-direct {v2}, Ljava/util/ArrayList;-><init>()V

    const/4 v3, 0x0

    :try_start_0
    new-instance v4, Ljava/io/BufferedReader;

    new-instance v5, Ljava/io/FileReader;

    invoke-direct {v5, v0}, Ljava/io/FileReader;-><init>(Ljava/io/File;)V

    invoke-direct {v4, v5}, Ljava/io/BufferedReader;-><init>(Ljava/io/Reader;)V

    move-object v3, v4

    :read_loop
    invoke-virtual {v3}, Ljava/io/BufferedReader;->readLine()Ljava/lang/String;

    move-result-object v4

    if-eqz v4, :close_reader

    invoke-virtual {v4}, Ljava/lang/String;->trim()Ljava/lang/String;

    move-result-object v4

    invoke-virtual {v4}, Ljava/lang/String;->isEmpty()Z

    move-result v1

    if-nez v1, :read_loop

    const-string v1, "#"

    invoke-virtual {v4, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z

    move-result v1

    if-nez v1, :read_loop

    const-string v1, "[|]"

    const/4 v6, 0x4

    invoke-virtual {v4, v1, v6}, Ljava/lang/String;->split(Ljava/lang/String;I)[Ljava/lang/String;

    move-result-object v5

    array-length v6, v5

    const/4 v1, 0x4

    if-lt v6, v1, :read_loop

    const/4 v1, 0x0

    aget-object v7, v5, v1

    invoke-virtual {v7}, Ljava/lang/String;->trim()Ljava/lang/String;

    move-result-object v7

    const/4 v1, 0x1

    aget-object v8, v5, v1

    invoke-virtual {v8}, Ljava/lang/String;->trim()Ljava/lang/String;

    move-result-object v8

    const/4 v1, 0x2

    aget-object v9, v5, v1

    invoke-virtual {v9}, Ljava/lang/String;->trim()Ljava/lang/String;

    move-result-object v9

    const/4 v1, 0x3

    aget-object v1, v5, v1

    invoke-virtual {v1}, Ljava/lang/String;->trim()Ljava/lang/String;

    move-result-object v1

    invoke-virtual {v7}, Ljava/lang/String;->isEmpty()Z

    move-result v6

    if-nez v6, :read_loop

    invoke-virtual {v8}, Ljava/lang/String;->isEmpty()Z

    move-result v6

    if-nez v6, :read_loop

    new-instance v12, Ljava/io/File;

    invoke-direct {v12, v8}, Ljava/io/File;-><init>(Ljava/lang/String;)V

    invoke-virtual {v12}, Ljava/io/File;->exists()Z

    move-result v6

    if-eqz v6, :read_loop

    invoke-static {p0, v7}, Lcom/android/server/pm/OneOSGuestApex;->hasActiveModule([Landroid/apex/ApexInfo;Ljava/lang/String;)Z

    move-result v6

    if-nez v6, :read_loop

    invoke-static {v1}, Lcom/android/server/pm/OneOSGuestApex;->parseVersion(Ljava/lang/String;)J

    move-result-wide v10

    const-wide/16 v12, 0x0

    cmp-long v6, v10, v12

    if-ltz v6, :read_loop

    new-instance v12, Landroid/apex/ApexInfo;

    invoke-direct {v12}, Landroid/apex/ApexInfo;-><init>()V

    iput-object v7, v12, Landroid/apex/ApexInfo;->moduleName:Ljava/lang/String;

    iput-object v8, v12, Landroid/apex/ApexInfo;->modulePath:Ljava/lang/String;

    iput-object v9, v12, Landroid/apex/ApexInfo;->preinstalledModulePath:Ljava/lang/String;

    iput-wide v10, v12, Landroid/apex/ApexInfo;->versionCode:J

    invoke-static {v10, v11}, Ljava/lang/Long;->toString(J)Ljava/lang/String;

    move-result-object v1

    iput-object v1, v12, Landroid/apex/ApexInfo;->versionName:Ljava/lang/String;

    const/4 v1, 0x1

    iput-boolean v1, v12, Landroid/apex/ApexInfo;->isFactory:Z

    iput-boolean v1, v12, Landroid/apex/ApexInfo;->isActive:Z

    const/4 v1, 0x0

    iput-boolean v1, v12, Landroid/apex/ApexInfo;->activeApexChanged:Z

    iput-boolean v1, v12, Landroid/apex/ApexInfo;->hasClassPathJars:Z

    invoke-virtual {v2, v12}, Ljava/util/ArrayList;->add(Ljava/lang/Object;)Z

    goto :read_loop

    :close_reader
    :try_end_0
    .catch Ljava/lang/Throwable; {:try_start_0 .. :try_end_0} :catch_io

    :after_read
    if-eqz v3, :merge_arrays

    :try_start_close
    invoke-virtual {v3}, Ljava/io/BufferedReader;->close()V
    :try_end_close
    .catch Ljava/lang/Throwable; {:try_start_close .. :try_end_close} :merge_arrays

    goto :merge_arrays

    :catch_io
    move-exception v0

    goto :after_read

    :merge_arrays
    invoke-virtual {v2}, Ljava/util/ArrayList;->size()I

    move-result v6

    if-nez v6, :build_merged

    return-object p0

    :build_merged
    array-length v1, p0

    add-int v0, v1, v6

    new-array v0, v0, [Landroid/apex/ApexInfo;

    const/4 v13, 0x0

    invoke-static {p0, v13, v0, v13, v1}, Ljava/lang/System;->arraycopy(Ljava/lang/Object;ILjava/lang/Object;II)V

    const/4 v13, 0x0

    :append_loop
    if-ge v13, v6, :done_merge

    invoke-virtual {v2, v13}, Ljava/util/ArrayList;->get(I)Ljava/lang/Object;

    move-result-object v12

    check-cast v12, Landroid/apex/ApexInfo;

    add-int v4, v1, v13

    aput-object v12, v0, v4

    add-int/lit8 v13, v13, 0x1

    goto :append_loop

    :done_merge
    return-object v0
.end method

.method public static mergeActiveApexInfos([Landroid/apex/ApexInfo;)[Landroid/apex/ApexInfo;
    .locals 0

    invoke-static {p0}, Lcom/android/server/pm/OneOSGuestApex;->mergeApexInfos([Landroid/apex/ApexInfo;)[Landroid/apex/ApexInfo;

    move-result-object p0

    return-object p0
.end method
"""

_GET_ALL_PAT = re.compile(
    r"(invoke-interface\s+\{[vp]\d+\},\s+Landroid/apex/IApexService;->getAllPackages\(\)\[Landroid/apex/ApexInfo;\s*\n\s*move-result-object\s+([vp]\d+))"
)
_GET_ACTIVE_PAT = re.compile(
    r"(invoke-interface\s+\{[vp]\d+\},\s+Landroid/apex/IApexService;->getActivePackages\(\)\[Landroid/apex/ApexInfo;\s*\n\s*move-result-object\s+([vp]\d+))"
)


def _find_target(root: Path) -> tuple[Path, Path]:
    for d in sorted(root.iterdir()):
        if d.is_dir() and d.name.startswith("smali"):
            cand = d / TARGET_REL
            if cand.is_file():
                return d, cand
    raise SystemExit("guest_apex_overlay: ApexManager$ApexManagerImpl.smali not found")


def _inject_merge(body: str, pat: re.Pattern[str], helper_method: str, label: str) -> str:
    matches = list(pat.finditer(body))
    if len(matches) != 1:
        raise SystemExit(
            f"guest_apex_overlay: expected 1 {label} call in ApexManager$ApexManagerImpl, found {len(matches)}"
        )
    m = matches[0]
    reg = m.group(2)
    replacement = (
        f"{m.group(1)}\n\n"
        f"    invoke-static/range {{{reg} .. {reg}}}, "
        f"Lcom/android/server/pm/OneOSGuestApex;->{helper_method}"
        f"([Landroid/apex/ApexInfo;)[Landroid/apex/ApexInfo;\n\n"
        f"    move-result-object {reg}"
    )
    return body[: m.start(1)] + replacement + body[m.end(1) :]


def patch_tree(root: Path) -> str | None:
    """Apply guest APEX overlay patch under decoded services.jar directory.

    Returns the modified smali directory name, or None if already patched.
    """
    smali_dir, target = _find_target(root)
    helper_path = smali_dir / HELPER_REL
    body = target.read_text(encoding="utf-8")

    already_patched = "Lcom/android/server/pm/OneOSGuestApex;" in body
    if already_patched and helper_path.is_file() and MARKER in helper_path.read_text(encoding="utf-8"):
        return None

    helper_path.parent.mkdir(parents=True, exist_ok=True)
    helper_path.write_text(HELPER_SMALI, encoding="utf-8")

    if not already_patched:
        body = _inject_merge(body, _GET_ALL_PAT, "mergeApexInfos", "getAllPackages")
        body = _inject_merge(body, _GET_ACTIVE_PAT, "mergeActiveApexInfos", "getActivePackages")
        target.write_text(body, encoding="utf-8")

    return smali_dir.name


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <decoded-services-dir>", file=sys.stderr)
        return 2
    changed = patch_tree(Path(sys.argv[1]))
    if changed:
        print(changed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
