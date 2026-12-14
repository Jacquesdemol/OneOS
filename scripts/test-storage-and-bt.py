#!/usr/bin/env python3
"""Automated tests for Track 1 (system.raw sparsification) and Track 2 (BT audio fixes)."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
ROOT_SH = (ROOT / "app-android/app/src/full/assets/root/oneos_root.sh").read_text(encoding="utf-8")
GUEST_START = (ROOT / "switcher/assets/guest_start.sh").read_text(encoding="utf-8")
GUEST_PREPARE = (ROOT / "switcher/assets/guest_prepare.sh").read_text(encoding="utf-8")
GUEST_PROPS = (ROOT / "switcher/assets/guest_props.sh").read_text(encoding="utf-8")
RETURN_SH = (ROOT / "switcher/assets/return_to_oneui.sh").read_text(encoding="utf-8")


def must(cond: bool, msg: str) -> None:
    if not cond:
        print(f"FAIL: {msg}", file=sys.stderr)
        sys.exit(1)


def test_sparsify_wiring() -> None:
    must("sparsify_file()" in ROOT_SH, "oneos_root.sh must define sparsify_file()")
    must("fallocate -d" in ROOT_SH, "sparsify_file() must use fallocate -d")
    must('system.raw|*_payload.img) sparsify_file "$dst" "$bytes" "$name"' in ROOT_SH,
         "do_receive must sparsify system.raw and *_payload.img")
    idx_sparsify = ROOT_SH.find('sparsify_file "$f" "$1" system.raw')
    idx_raw_id = ROOT_SH.find('write_raw_id "$1" "$2"')
    must(idx_sparsify != -1 and idx_raw_id != -1 and idx_sparsify < idx_raw_id,
         "do_keep_raw must sparsify system.raw before write_raw_id")
    # Ensure warm_cache and $STAGE/data are never touched by sparsify_file
    fn_start = ROOT_SH.find("sparsify_file()")
    fn_end = ROOT_SH.find("do_receive()", fn_start)
    fn_body = ROOT_SH[fn_start:fn_end]
    must("warm_cache" not in fn_body and "$STAGE/data" not in fn_body,
         "sparsify_file() must not touch warm_cache or $STAGE/data")


def test_fallocate_dig_holes_preserves_sha256() -> None:
    fallocate = shutil.which("fallocate")
    if not fallocate:
        print("SKIP: fallocate not installed in test host")
        return
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "mock_system.raw"
        # 2 MiB: 128 KiB non-zero header + 1792 KiB zero blocks + 128 KiB non-zero tail
        data = (b"\x53\xef" * 65536) + (b"\x00" * (1792 * 1024)) + (b"\xaa\x55" * 65536)
        p.write_bytes(data)
        sha_before = hashlib.sha256(p.read_bytes()).hexdigest()
        size_before = p.stat().st_size
        blocks_before = p.stat().st_blocks

        res = subprocess.run([fallocate, "-d", str(p)], capture_output=True, text=True)
        if res.returncode != 0:
            print(f"SKIP: host filesystem does not support fallocate -d ({res.stderr.strip()})")
            return

        sha_after = hashlib.sha256(p.read_bytes()).hexdigest()
        size_after = p.stat().st_size
        blocks_after = p.stat().st_blocks

        must(size_after == size_before, f"logical size changed: {size_before} -> {size_after}")
        must(sha_after == sha_before, "SHA-256 changed after fallocate -d!")
        must(blocks_after < blocks_before, f"expected fewer allocated blocks: {blocks_before} -> {blocks_after}")


def test_bt_fixes_and_teardown() -> None:
    # 1. QTI HIDL l_a2dp_format must not be restricted solely to dm1q
    idx_a2f = GUEST_START.find('session: l_a2dp_format=$A2F')
    must(idx_a2f != -1, "guest_start.sh must contain l_a2dp_format block")
    a2f_block = GUEST_START[idx_a2f : idx_a2f + 1800]
    must('= dm1q' not in a2f_block, "QTI HIDL l_a2dp_format must not be hardcoded to dm1q only")
    must('OneOSAudioParam "l_a2dp_format=$A2F"' in a2f_block,
         "QTI HIDL path must deliver l_a2dp_format via OneOSAudioParam")
    must('af_pid=$(dumpsys --pid media.audio_flinger' in a2f_block,
         "QTI HIDL path must re-apply l_a2dp_format if media.audio_flinger restarts")

    # 2. HyperOS must preserve guest_bt_sw and guest_bt_mod markers
    idx_mi = GUEST_PREPARE.find('apm_copy "$APM_X" "$APM_OV/up/audio_policy_configuration_mi.xml"')
    must(idx_mi != -1, "guest_prepare.sh must contain HyperOS APM block")
    mi_block = GUEST_PREPARE[idx_mi : idx_mi + 1400]
    must('echo module > "$STAGE/guest_bt_mod"' in mi_block,
         "HyperOS APM block must write guest_bt_mod when vendor BT module is added")
    must('echo module > "$STAGE/guest_bt_sw"' in mi_block,
         "HyperOS APM block must write guest_bt_sw on QTI when vendor BT module is added")

    # 3. HFP/SCO bluetooth.sco.managed_by_audio must be dropped across all guests (incl. ColorOS)
    idx_sco = GUEST_PROPS.find("SCO=bluetooth.sco.managed_by_audio")
    must(idx_sco != -1, "guest_props.sh must contain SCO=bluetooth.sco.managed_by_audio")
    sco_block = GUEST_PROPS[idx_sco : idx_sco + 450]
    must('if [ "$GUEST_OPLUS" = 0 ]; then' not in sco_block,
         "bluetooth.sco.managed_by_audio removal must apply to ColorOS/OPlus guests too")
    must('if [ "$(getprop "$SCO")" != true ]; then' in sco_block,
         "bluetooth.sco.managed_by_audio removal must respect host One UI value")

    # 4. return_to_oneui.sh must restore BT props and stop oneos_btaudio cleanly
    must("bluetooth.sco.managed_by_audio persist.bluetooth.a2dp_offload.disabled" in RETURN_SH,
         "return_to_oneui.sh must restore BT audio properties on in-place return")
    must('pkill -9 -f "$S/oneos_btaudio"' in RETURN_SH,
         "return_to_oneui.sh must stop oneos_btaudio on in-place return")


def main() -> None:
    test_sparsify_wiring()
    test_fallocate_dig_holes_preserves_sha256()
    test_bt_fixes_and_teardown()
    print("OK: all storage sparsification and Bluetooth audio invariants passed")


if __name__ == "__main__":
    main()
