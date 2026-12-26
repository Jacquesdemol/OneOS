#!/usr/bin/env python3
"""Automated tests for switcher/patches/guest_sched_policy_root.py."""

from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent


def must(cond: bool, msg: str) -> None:
    if not cond:
        print(f"FAIL: {msg}", file=sys.stderr)
        sys.exit(1)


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

            r2 = subprocess.run([sys.executable, "-I", str(patcher), str(dec_dir)], capture_output=True, text=True)
            must(r2.returncode == 0 and r2.stdout.strip() == "smali_classes2",
                 f"guest_sched_policy_root {name} second run failed: {r2.stderr}")
            out2 = cls.read_text(encoding="utf-8")
            must(out2 == out1 and out2.count(mark) == 1,
                 f"guest_sched_policy_root {name} not idempotent")


def main() -> None:
    test_guest_sched_policy_root()
    print("OK: all guest_sched_policy_root invariants passed")


if __name__ == "__main__":
    main()
