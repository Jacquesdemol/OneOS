#!/usr/bin/env python3
"""Automated tests for oneos_simg2img.c, gsi_install.sh, and gsi_treble MVP invariants."""

from pathlib import Path
import gzip
import lzma
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
SIMG_C = ROOT / "switcher/native/oneos_simg2img.c"
GSI_SH = ROOT / "switcher/assets/gsi_install.sh"
PREPARE_SH = (ROOT / "switcher/assets/guest_prepare.sh").read_text(encoding="utf-8")
PROPS_SH = (ROOT / "switcher/assets/guest_props.sh").read_text(encoding="utf-8")
START_SH = (ROOT / "switcher/assets/guest_start.sh").read_text(encoding="utf-8")
SWITCH_SH = (ROOT / "switcher/assets/oneos_switch.sh").read_text(encoding="utf-8")
RETURN_SH = (ROOT / "switcher/assets/return_to_oneui.sh").read_text(encoding="utf-8")


def must(cond: bool, msg: str) -> None:
    if not cond:
        print(f"FAIL: {msg}", file=sys.stderr)
        sys.exit(1)


def make_sparse_image(blk_sz: int, chunks: list[tuple[int, int, bytes]]) -> bytes:
    """Build an Android Sparse v1.0 image from (chunk_type, chunk_blks, payload) tuples."""
    total_blks = sum(blks for ctype, blks, _ in chunks if ctype != 0xCAC4)
    out = bytearray(
        struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, blk_sz, total_blks, len(chunks), 0)
    )
    for ctype, blks, payload in chunks:
        out += struct.pack("<HHII", ctype, 0, blks, 12 + len(payload))
        out += payload
    return bytes(out)


def make_fake_ext4(blk_sz: int = 4096) -> bytes:
    buf = bytearray(blk_sz * 4)
    struct.pack_into("<H", buf, 1080, 0xEF53)
    buf[0:16] = b"FAKE_EXT4_HEADER"
    buf[blk_sz : blk_sz + 8] = b"BLK1DATA"
    return bytes(buf)


def make_fake_erofs(blk_sz: int = 4096) -> bytes:
    buf = bytearray(blk_sz * 2)
    struct.pack_into("<I", buf, 1024, 0xE0F5E1E2)
    return bytes(buf)


def test_simg2img_and_installer() -> None:
    cc = shutil.which("clang") or shutil.which("gcc")
    must(cc is not None, "clang or gcc is required to test oneos_simg2img.c")

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        bin_path = td_path / "oneos_simg2img"
        subprocess.run([cc, "-O2", "-Wall", "-Wextra", "-Werror", str(SIMG_C), "-o", str(bin_path)], check=True)

        # Build sparse image with RAW + DONT_CARE + FILL(zero) + FILL(pattern) + CRC32
        raw_blk0 = bytearray(4096)
        struct.pack_into("<H", raw_blk0, 1080, 0xEF53)
        raw_blk0[0:8] = b"EXT4RAW!"
        sparse_bytes = make_sparse_image(
            4096,
            [
                (0xCAC1, 1, bytes(raw_blk0)),        # blk 0: RAW ext4 superblock
                (0xCAC3, 2, b""),                    # blk 1..2: DONT_CARE (zeros / hole)
                (0xCAC2, 1, b"\x00\x00\x00\x00"),    # blk 3: FILL zero (hole)
                (0xCAC2, 1, b"\xAA\xBB\xCC\xDD"),    # blk 4: FILL pattern
                (0xCAC4, 0, b"\x12\x34\x56\x78"),    # CRC32 chunk (ignored)
            ],
        )
        expected_raw = bytes(raw_blk0) + (b"\x00" * (4096 * 3)) + (b"\xAA\xBB\xCC\xDD" * 1024)

        sp_file = td_path / "test.sparse.img"
        out_raw = td_path / "test.out.raw"
        sp_file.write_bytes(sparse_bytes)

        # --check must return 0 for sparse, 1 for raw
        must(subprocess.run([str(bin_path), "--check", str(sp_file)]).returncode == 0,
             "oneos_simg2img --check should return 0 on sparse image")
        must(subprocess.run([str(bin_path), "--check", str(sp_file)]).returncode == 0, "repeat check")

        res = subprocess.run([str(bin_path), str(sp_file), str(out_raw)], capture_output=True, text=True)
        must(res.returncode == 0, f"oneos_simg2img failed: {res.stderr}")
        must(out_raw.read_bytes() == expected_raw, "converted raw bytes do not match expected")
        must(subprocess.run([str(bin_path), "--check", str(out_raw)]).returncode == 1,
             "oneos_simg2img --check should return 1 on raw image")

        # Corrupted/truncated sparse must fail non-zero and leave no output
        bad_sp = td_path / "bad.sparse.img"
        bad_out = td_path / "bad.raw"
        bad_sp.write_bytes(sparse_bytes[:64])
        must(subprocess.run([str(bin_path), str(bad_sp), str(bad_out)], capture_output=True).returncode != 0,
             "truncated sparse image must fail")
        must(not bad_out.exists(), "failed conversion must delete partial output")

        # End-to-end gsi_install.sh tests (--no-mount --skip-fsck)
        stage = td_path / "stage"
        stage.mkdir()
        shutil.copy2(bin_path, stage / "oneos_simg2img")

        # 1) .img.xz containing sparse ext4
        xz_in = td_path / "RisingOS-9.0-GSI_treble_arm64-ab-VANILLA-20261207.img.xz"
        xz_in.write_bytes(lzma.compress(sparse_bytes))
        r1 = subprocess.run(
            ["sh", str(GSI_SH), "--file", str(xz_in), "--name", "rising_xz", "--stage", str(stage),
             "--no-mount", "--skip-fsck"],
            capture_output=True, text=True,
        )
        # On a small tmpfs CI runner free space might be < 8 GiB, so only assert full flow when space passes.
        if "insufficient space" in r1.stdout:
            print("NOTE: skipping full gsi_install.sh decompression (tmpfs < 8 GiB); verifying --inspect instead")
            ri = subprocess.run(["sh", str(GSI_SH), "--inspect", str(sp_file)], capture_output=True, text=True, check=True)
            must("sparse=1" in ri.stdout, f"--inspect sparse=1 missing: {ri.stdout}")
            erofs_f = td_path / "erofs.img"
            erofs_f.write_bytes(make_fake_erofs())
            re = subprocess.run(["sh", str(GSI_SH), "--inspect", str(erofs_f)], capture_output=True, text=True, check=True)
            must("sparse=0" in re.stdout and "fs_type=erofs" in re.stdout, f"--inspect erofs mismatch: {re.stdout}")
            ext4_f = td_path / "ext4.img"
            ext4_f.write_bytes(make_fake_ext4())
            r4 = subprocess.run(["sh", str(GSI_SH), "--inspect", str(ext4_f)], capture_output=True, text=True, check=True)
            must("sparse=0" in r4.stdout and "fs_type=ext4" in r4.stdout, f"--inspect ext4 mismatch: {r4.stdout}")
        else:
            must(r1.returncode == 0 and "@@OK gsi_install rising_xz ext4" in r1.stdout,
                 f"gsi_install .img.xz sparse ext4 failed: {r1.stdout}\n{r1.stderr}")
            gj = (stage / "guests/rising_xz/guest.json").read_text(encoding="utf-8")
            must('"profile": "gsi_treble"' in gj and '"rom_family": "rising_revived"' in gj and '"sparse_input": true' in gj,
                 f"unexpected guest.json: {gj}")
            must((stage / "guests/rising_xz/system.raw").read_bytes() == expected_raw,
                 "installed system.raw bytes mismatch")

            # 2) .img.gz containing raw ext4
            gz_in = td_path / "generic-gsi.img.gz"
            gz_in.write_bytes(gzip.compress(make_fake_ext4()))
            r2 = subprocess.run(
                ["sh", str(GSI_SH), "--file", str(gz_in), "--name", "generic_gz", "--stage", str(stage),
                 "--no-mount", "--skip-fsck"],
                capture_output=True, text=True,
            )
            must(r2.returncode == 0 and "@@OK gsi_install generic_gz ext4" in r2.stdout,
                 f"gsi_install .img.gz failed: {r2.stdout}\n{r2.stderr}")

            # 3) --list must report both installed slots
            rl = subprocess.run(["sh", str(GSI_SH), "--list", "--stage", str(stage)], capture_output=True, text=True, check=True)
            must("@@GUEST rising_xz rising_revived ext4" in rl.stdout and "@@GUEST generic_gz treble_gsi ext4" in rl.stdout,
                 f"gsi_install --list mismatch: {rl.stdout}")

            # 4) Garbage image must fail cleanly
            bad_in = td_path / "garbage.img"
            bad_in.write_bytes(b"NOT_AN_IMAGE" * 200)
            r3 = subprocess.run(
                ["sh", str(GSI_SH), "--file", str(bad_in), "--name", "bad_gsi", "--stage", str(stage),
                 "--no-mount", "--skip-fsck"],
                capture_output=True, text=True,
            )
            must(r3.returncode != 0 and "@@ERR unsupported filesystem" in r3.stdout,
                 f"garbage image must be rejected: {r3.stdout}")


def test_gsi_treble_invariants() -> None:
    gsi_txt = GSI_SH.read_text(encoding="utf-8")
    # Strict host safety: never invoke fastboot or write block partitions.
    for forbidden in ("fastboot ", "/dev/block/by-name"):
        must(forbidden not in gsi_txt.replace("Never writes to /dev/block/by-name/*, fastboot", ""),
             f"gsi_install.sh must not reference {forbidden!r}")
    must("Doze-off/Rising-revived_treble" in gsi_txt and "2026-12-07" in gsi_txt,
         "gsi_install.sh must document Doze-off/Rising-revived_treble 2026-12-07")
    must('GSI_TREBLE=1' in PREPARE_SH and 'ONEOS_GSI_ALLOW_UNGUARDED' in PREPARE_SH,
         "guest_prepare.sh must gate GSI_TREBLE unguarded boot explicitly")
    must('ROOTFS_FS=erofs' in PREPARE_SH and 'e0f5e1e2' in PREPARE_SH,
         "guest_prepare.sh must support erofs system.raw mounts")
    must('PRODUCT_MOUNT=1' in PREPARE_SH and '$ROOTFS/system/product' in PREPARE_SH,
         "guest_prepare.sh must isolate /product -> /system/product for SAR GSIs")
    must('rw-system.sh' in PREPARE_SH and 'phh-securize.sh' in PREPARE_SH and 'gsi_stubs' in PREPARE_SH,
         "guest_prepare.sh must neutralize rw-system.sh and phh scripts via RO stubs")
    must('a17_gsi' in PROPS_SH and 'ro.treble.enabled=true' in PROPS_SH and 'ro.rising.battery_capacity=' in PROPS_SH,
         "guest_props.sh must include gsi_treble / RisingOS props")
    must('oneos_gsi_watchdog' in START_SH and 'BOOT_OK' in START_SH and 'BOOT_CRASH_LOOP' in START_SH and 'boot_summary.txt' in START_SH,
         "guest_start.sh must launch oneos_gsi_watchdog with BOOT_OK/timeout/crash-loop summary")
    must('com.google.android.as.oss' in SWITCH_SH and 'GSI_TREBLE' in SWITCH_SH,
         "oneos_switch.sh must disable Private Compute Services and BT by default for gsi_treble")
    must('oneos_gsi_watchdog' in RETURN_SH and 'gsi_latest' in RETURN_SH and '$S/guest_gsi_treble' in RETURN_SH,
         "return_to_oneui.sh must stop GSI watchdog, export gsi_latest logs, and remove marker")


def test_guest_sched_policy_root() -> None:
    patcher = ROOT / "switcher/patches/guest_sched_policy_root.py"
    mark = "# OneOS: uid 0 (the guest audioserver)"

    fixtures = {
        "ifeq_0x3e9": (
            ".class public Lcom/android/server/os/SchedulingPolicyService;\n"
            ".method public requestPriority(IIIZ)I\n"
            "    .registers 6\n"
            "    invoke-static {}, Landroid/os/Binder;->getCallingUid()I\n"
            "    .line 10\n"
            "    move-result v0\n"
            "    const/16 v1, 0x3e9\n"
            "    if-eq v0, v1, :cond_ok\n"
            "    const/4 v0, -0x1\n"
            "    return v0\n"
            "    :cond_ok\n"
            "    const/4 v0, 0x0\n"
            "    return v0\n"
            ".end method\n",
            "if-eqz v0, :cond_ok",
        ),
        "sparse_switch": (
            ".class public Lcom/android/server/os/SchedulingPolicyService;\n"
            ".method public final requestPriority(IIIZ)I\n"
            "    .registers 6\n"
            "    invoke-static {}, Landroid/os/Binder;->getCallingUid()I\n"
            "    move-result v0\n"
            "    sparse-switch v0, :sswitch_data_0\n"
            "    const/4 v0, -0x1\n"
            "    return v0\n"
            "    :sswitch_ok\n"
            "    const/4 v0, 0x0\n"
            "    return v0\n"
            "    :sswitch_data_0\n"
            "    .sparse-switch\n"
            "        0x3e9 -> :sswitch_ok\n"
            "        0x411 -> :sswitch_ok\n"
            "    .end sparse-switch\n"
            ".end method\n",
            "if-eqz v0, :sswitch_ok",
        ),
        "is_permitted": (
            ".class public Lcom/android/server/os/SchedulingPolicyService;\n"
            ".method private isPermitted()Z\n"
            "    .registers 3\n"
            "    invoke-static {}, Landroid/os/Binder;->getCallingUid()I\n"
            "    move-result v0\n"
            "    .local v0, \"uid\":I\n"
            "    const/16 v1, 0x411\n"
            "    if-ne v0, v1, :cond_no\n"
            "    const/4 v0, 0x1\n"
            "    return v0\n"
            "    :cond_no\n"
            "    const/4 v0, 0x0\n"
            "    return v0\n"
            ".end method\n"
            ".method public requestPriority(IIIZ)I\n"
            "    .registers 6\n"
            "    invoke-direct {p0}, Lcom/android/server/os/SchedulingPolicyService;->isPermitted()Z\n"
            "    move-result v0\n"
            "    return v0\n"
            ".end method\n",
            "if-nez v0, :oneos_sched_not_root",
        ),
        "hoisted_const": (
            ".class public Lcom/android/server/os/SchedulingPolicyService;\n"
            ".method public requestPriority(IIIZ)I\n"
            "    .registers 6\n"
            "    const/16 v1, 0x411\n"
            "    invoke-static {}, Landroid/os/Binder;->getCallingUid()I\n"
            "    move-result v0\n"
            "    if-eq v0, v1, :cond_allow\n"
            "    const/4 v0, -0x1\n"
            "    return v0\n"
            "    :cond_allow\n"
            "    const/4 v0, 0x0\n"
            "    return v0\n"
            ".end method\n",
            "if-eqz v0, :cond_allow",
        ),
        "if_ne_fallthrough": (
            ".class public Lcom/android/server/os/SchedulingPolicyService;\n"
            ".method public requestPriority(IIIZ)I\n"
            "    .registers 6\n"
            "    invoke-static {}, Landroid/os/Binder;->getCallingUid()I\n"
            "    move-result v0\n"
            "    const/16 v1, 0x417\n"
            "    if-ne v0, v1, :cond_deny\n"
            "    const/4 v0, 0x0\n"
            "    return v0\n"
            "    :cond_deny\n"
            "    const/4 v0, -0x1\n"
            "    return v0\n"
            ".end method\n",
            ":oneos_sched_root_ok",
        ),
    }

    with tempfile.TemporaryDirectory() as td:
        for name, (smali, expected_snippet) in fixtures.items():
            dec_dir = Path(td) / name
            cls = dec_dir / "smali_classes2/com/android/server/os/SchedulingPolicyService.smali"
            cls.parent.mkdir(parents=True)
            cls.write_text(smali, encoding="utf-8")

            r1 = subprocess.run([sys.executable, "-I", str(patcher), str(dec_dir)], capture_output=True, text=True)
            must(r1.returncode == 0, f"guest_sched_policy_root {name} failed: {r1.stderr}")
            must(r1.stdout.strip() == "smali_classes2", f"guest_sched_policy_root {name} dir mismatch: {r1.stdout!r}")
            out1 = cls.read_text(encoding="utf-8")
            must(mark in out1 and expected_snippet in out1,
                 f"guest_sched_policy_root {name} missing {expected_snippet!r}:\n{out1}")
            must(out1.count(mark) == 1, f"guest_sched_policy_root {name} should insert MARK once")

            # Idempotency check
            r2 = subprocess.run([sys.executable, "-I", str(patcher), str(dec_dir)], capture_output=True, text=True)
            must(r2.returncode == 0 and r2.stdout.strip() == "smali_classes2",
                 f"guest_sched_policy_root {name} second run failed: {r2.stderr}")
            out2 = cls.read_text(encoding="utf-8")
            must(out2 == out1 and out2.count(mark) == 1,
                 f"guest_sched_policy_root {name} not idempotent")


def main() -> None:
    test_simg2img_and_installer()
    test_gsi_treble_invariants()
    test_guest_sched_policy_root()
    print("OK: all oneos_simg2img, gsi_install.sh, gsi_treble, and guest_sched_policy_root invariants passed")


if __name__ == "__main__":
    main()
