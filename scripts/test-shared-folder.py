#!/usr/bin/env python3
"""Automated invariant tests for OneOS_Shared and Bring Apps apk_only wiring."""

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
GUEST_PREPARE = (ROOT / "switcher/assets/guest_prepare.sh").read_text(encoding="utf-8")
GUEST_START = (ROOT / "switcher/assets/guest_start.sh").read_text(encoding="utf-8")
RETURN_SH = (ROOT / "switcher/assets/return_to_oneui.sh").read_text(encoding="utf-8")
SWITCH_SH = (ROOT / "switcher/assets/oneos_switch.sh").read_text(encoding="utf-8")
ROOT_SH = (ROOT / "app-android/app/src/full/assets/root/oneos_root.sh").read_text(encoding="utf-8")


def must(cond: bool, msg: str) -> None:
    if not cond:
        print(f"FAIL: {msg}", file=sys.stderr)
        sys.exit(1)


def test_guest_prepare_creates_shared_folder_before_bridges() -> None:
    idx_create = GUEST_PREPARE.find("mkdir -p /data/media/0/OneOS_Shared")
    idx_bridges = GUEST_PREPARE.find('$BB mount --bind "$STAGE/data/$s" "/data/$h"')
    must(idx_create != -1, "guest_prepare.sh must create /data/media/0/OneOS_Shared")
    must(idx_bridges != -1, "guest_prepare.sh must contain bridges mount loop")
    must(idx_create < idx_bridges, "OneOS_Shared must be created before /data/media bridge hides host storage")
    block = GUEST_PREPARE[max(0, idx_create - 300) : idx_create + 500]
    must('ONEOS_SHARED_FOLDER:-1' in block, "OneOS_Shared creation must respect ONEOS_SHARED_FOLDER (default 1)")
    must("[ ! -L /data/media/0/OneOS_Shared ]" in block, "OneOS_Shared creation must refuse symlinks")
    must("chown 1023:1023 /data/media/0/OneOS_Shared" in block, "OneOS_Shared must be owned by 1023:1023")
    must("chmod 0770 /data/media/0/OneOS_Shared" in block, "OneOS_Shared must be mode 0770")
    must("chcon u:object_r:media_rw_data_file:s0 /data/media/0/OneOS_Shared" in block, "OneOS_Shared must have media_rw_data_file label")
    # Host namespace must never bind-mount OneOS_Shared (zero /proc/1/mountinfo leak).
    must("mount --bind" not in block, "guest_prepare.sh must not bind-mount OneOS_Shared in host namespace")


def test_guest_start_rprivate_and_noexec() -> None:
    idx_rprivate = GUEST_START.find("mount --make-rprivate /")
    idx_share_dirs = GUEST_START.find('ONEOS_SHARED_FOLDER:-1')
    idx_hold = GUEST_START.find('SHARE_HOLD=/dev/.oneos_share')
    must(idx_rprivate != -1, "guest_start.sh must make / rprivate before SHARE_HOLD")
    must(idx_share_dirs != -1 and idx_hold != -1, "guest_start.sh must configure SHARE_DIRS and SHARE_HOLD")
    must(idx_rprivate < idx_share_dirs, "SHARE_DIRS/SHARE_HOLD must run after mount --make-rprivate /")

    hold_block = GUEST_START[idx_share_dirs - 100 : idx_hold + 1600]
    must('OneOS_Shared' in hold_block, "SHARE_DIRS must include OneOS_Shared")
    must('[ -n "$SHARE_DIRS" ]' in hold_block, "SHARE_HOLD must run whenever SHARE_DIRS is non-empty (independent of ONEOS_SHARE_FILES)")
    must('umount -l /postinstall/data/media' in hold_block, "SHARE_HOLD must unmount /postinstall/data/media in guest ns")
    must('stat -c %d:%i "$SRC"' in hold_block, "SHARE_HOLD must verify host storage inode differs from guest /data/media/0")
    must('[ -d "$SRC/$d" ] && [ ! -L "$SRC/$d" ]' in hold_block, "SHARE_HOLD must reject symlinked source folders")
    must('mount --make-private "$SHARE_HOLD"' in hold_block, "SHARE_HOLD tmpfs must be private")
    must('mount --make-private "$SHARE_HOLD/$d"' in hold_block, "each held bind must be private")

    idx_bind = GUEST_START.find('if [ -n "$SHARE_HELD" ]; then')
    must(idx_bind != -1, "guest_start.sh must bind SHARE_HELD after gvld mounts storage")
    bind_block = GUEST_START[idx_bind : idx_bind + 1200]
    must('[ -L "$t" ]' in bind_block, "guest_start.sh must reject symlinked target mountpoints")
    must('"$PT/0/$d" "/data/media/0/$d"' in bind_block, "guest_start.sh must bind both pass_through and /data/media/0")
    must('remount,bind,nosuid,nodev,noexec' in bind_block, "OneOS_Shared binds must be remounted nosuid,nodev,noexec")


def test_return_to_oneui_targeted_fixup_and_rescan() -> None:
    idx_fixup = RETURN_SH.find("find /data/media/0/OneOS_Shared -mindepth 1")
    idx_enforce = RETURN_SH.find('setenforce 1 2>/dev/null')
    must(idx_fixup != -1, "return_to_oneui.sh must normalize OneOS_Shared entries")
    must(idx_enforce != -1, "return_to_oneui.sh must restore SELinux Enforcing")
    must(idx_fixup < idx_enforce, "OneOS_Shared normalization must run before setenforce 1")

    fix_block = RETURN_SH[max(0, idx_fixup - 200) : idx_fixup + 500]
    code_lines = "\n".join(ln for ln in fix_block.splitlines() if not ln.lstrip().startswith("#"))
    must("[ ! -L /data/media/0/OneOS_Shared ]" in code_lines, "return fixup must reject symlinked OneOS_Shared")
    must(r"\( ! -user 1023 -o ! -group 1023 \)" in code_lines, "return fixup must target only non-1023:1023 entries")
    must("chown -R" not in code_lines, "return fixup must NOT run a blind chown -R")
    must('[ -L "$_sf" ] && continue' in code_lines, "return fixup must skip symlinks inside OneOS_Shared")
    must('chown -h 1023:1023 "$_sf"' in code_lines, "return fixup must use chown -h")
    must('chcon -h u:object_r:media_rw_data_file:s0 "$_sf"' in code_lines, "return fixup must use chcon -h")

    idx_gate_c = RETURN_SH.find("check_host_apex.sh after-inplace")
    idx_rescan = RETURN_SH.find("file:///storage/emulated/0/OneOS_Shared")
    must(idx_gate_c != -1 and idx_rescan != -1, "return_to_oneui.sh must trigger async MediaProvider rescan for OneOS_Shared")
    must(idx_rescan > idx_gate_c, "OneOS_Shared rescan must run after Gate C")


def test_switch_and_root_and_apk_only_wiring() -> None:
    must('case "${ONEOS_SHARED_FOLDER:-1}" in 0|1)' in SWITCH_SH, "oneos_switch.sh must validate ONEOS_SHARED_FOLDER")
    must("ONEOS_SHARED_FOLDER" in ROOT_SH, "oneos_root.sh must handle ONEOS_SHARED_FOLDER")
    must('"$NEW/apk_only"' in ROOT_SH, "oneos_root.sh bring_one must write apk_only marker")
    must('"$dst/apk_only"' in ROOT_SH, "oneos_root.sh do_bring_status must detect apk_only marker")
    must('--apk-only' in ROOT_SH, "oneos_root.sh do_bring_add must accept --apk-only")
    must('if [ -f "$d/apk_only" ] && [ ! -L "$d/apk_only" ]; then apk_only=1; fi' in GUEST_START,
         "guest_start.sh restore_one must detect non-symlink apk_only marker")
    must('if [ "$system_copy" = 0 ] && [ "$apk_only" = 0 ]; then' in GUEST_START,
         "guest_start.sh restore_one must skip restore_dir when apk_only=1")


def main() -> None:
    test_guest_prepare_creates_shared_folder_before_bridges()
    test_guest_start_rprivate_and_noexec()
    test_return_to_oneui_targeted_fixup_and_rescan()
    test_switch_and_root_and_apk_only_wiring()
    print("OK: all OneOS_Shared and apk_only invariants passed")


if __name__ == "__main__":
    main()
