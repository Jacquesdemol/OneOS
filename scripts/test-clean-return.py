#!/usr/bin/env python3
"""Regression tests for clean/fast in-place return, Warm-Stage re-entry caches, and ColorOS 17 upstream sync."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent


class CleanReturnAndSyncTests(unittest.TestCase):
    def test_return_to_oneui_clean_fast_and_coloros_resets(self):
        ret = (ROOT / "switcher/assets/return_to_oneui.sh").read_text()
        self.assertIn('wdog_feeder.pid', ret)
        self.assertIn('pkill -f "oneos_wdog_feeder.sh"', ret)
        self.assertIn('ltry -lt 25', ret)
        self.assertIn('stage loop devices still attached ($fatal_loops) after 5s drain', ret)
        self.assertIn('still draining read-only (autoclear=1, no mounts, no holders); continuing in-place return', ret)
        self.assertIn('cgroup.freeze', ret)
        self.assertIn('sys.shutdown.requested', ret)
        self.assertIn('/sys/class/lcd/panel/local_hbm', ret)
        self.assertIn('/sys/class/power_supply/battery/lcd', ret)
        self.assertIn('SOAK=${ONEOS_RETURN_SOAK:-10}', ret)
        self.assertIn('ONEOS_RETURN_DEBUG_WATCHERS:-0', ret)
        self.assertIn("case \"$*\" in *'!!! '*) RETURN_WARN=1 ;; esac", ret)
        self.assertIn("Clean return: stopped background logcat and skipped store_watch", ret)
        # Verify loop polling uses fast 0.2s/0.1s intervals instead of 1s composer/audio sleeps
        self.assertIn('sleep 0.2', ret)
        self.assertIn('while [ $an -lt 20 ]; do', ret)

    def test_guest_props_restore_persist_retries_and_recovers(self):
        gp_path = ROOT / "switcher/assets/guest_props.sh"
        src = gp_path.read_text()
        self.assertIn('echo "$FRPL" > "$STAGE/guest_frp_loop"', src)
        self.assertIn('if [ -f "$STAGE/guest_frp_loop" ]; then', src)
        self.assertIn('PREF="$STAGE/props.pre_guest"', src)
        self.assertIn('for pass in 1 2; do', src)

        # Exercise restore-persist in a real sh subprocess where first resetprop write fails then retry succeeds.
        section = src.split("restore-persist)\n", 1)[1].split(";;\n*)", 1)[0]
        header = (
            'set -u\n'
            'STAGE="$TEST_STAGE"; SNAP="$STAGE/persist_props.snapshot"; SNAP_FILE="$SNAP"\n'
            'BLANKED="$STAGE/guest_props.blanked"; BOOT_ID="test-boot"\n'
            'RP="$TEST_RP"; STORE_SESSION=0; set -- restore-persist ""\n'
        )
        body = '    NOW="$STAGE/persist_props.now"' + section.split('    NOW="$STAGE/persist_props.now"', 1)[1]
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            stage = t / "stage"
            stage.mkdir()
            (stage / "persist_session.active").write_text("boot_id=test-boot\n")
            (stage / "persist_props.snapshot").write_text("persist.sys.foo=bar\npersist.sys.keep=1\n")
            rp = t / "resetprop"
            rp.write_text(
                '#!/bin/sh\n'
                'cnt=$(cat "$TEST_STAGE/rp_calls" 2>/dev/null || echo 0)\n'
                'cnt=$((cnt + 1)); echo "$cnt" > "$TEST_STAGE/rp_calls"\n'
                'if [ "$cnt" -eq 1 ]; then exit 1; fi\n'
                'if [ "${1:-}" = "-p" ]; then\n'
                '    printf "%s=%s\\n" "$2" "$3" >> "$TEST_STAGE/rp_writes"\n'
                '    [ "$2" = "persist.sys.foo" ] && printf "%s\\n" "$3" > "$TEST_STAGE/val_foo"\n'
                'fi\n'
                'exit 0\n'
            )
            rp.chmod(0o755)
            bin_dir = t / "bin"
            bin_dir.mkdir()
            (bin_dir / "getprop").write_text(
                '#!/bin/sh\n'
                'if [ $# -eq 0 ]; then\n'
                '    val=$(cat "$TEST_STAGE/val_foo" 2>/dev/null || echo "wrong")\n'
                '    echo "[persist.sys.foo]: [$val]"\n'
                '    echo "[persist.sys.keep]: [1]"\n'
                'elif [ "$1" = "persist.sys.foo" ]; then\n'
                '    cat "$TEST_STAGE/val_foo" 2>/dev/null || echo "wrong"\n'
                'elif [ "$1" = "persist.sys.keep" ]; then\n'
                '    echo "1"\n'
                'fi\n'
            )
            (bin_dir / "getprop").chmod(0o755)
            script = t / "run_restore.sh"
            script.write_text(header + body)
            env = dict(os.environ, TEST_STAGE=str(stage), TEST_RP=str(rp), PATH=f"{bin_dir}:{os.environ['PATH']}")
            r = subprocess.run(["sh", str(script), "restore-persist"], env=env, capture_output=True, text=True)
            self.assertEqual(0, r.returncode, r.stdout + r.stderr)
            self.assertFalse((stage / "persist_session.active").exists())
            self.assertEqual(2, int((stage / "rp_calls").read_text().strip()))

            # Also verify fail-closed behavior if resetprop keeps failing and getprop never updates
            (stage / "persist_session.active").write_text("boot_id=test-boot\n")
            (stage / "val_foo").unlink()
            rp.write_text('#!/bin/sh\nexit 1\n')
            r2 = subprocess.run(["sh", str(script), "restore-persist"], env=env, capture_output=True, text=True)
            self.assertNotEqual(0, r2.returncode)
            self.assertTrue((stage / "persist_session.active").exists())

    def test_a16_connectivity_compat_nspq_and_poll_on_open(self):
        patcher = ROOT / "switcher/patches/a16_connectivity_compat.py"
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
            deps = sdir / "com/android/server/net/NetworkPolicyManagerService$Dependencies.smali"
            deps.write_text(
                ".class public Lcom/android/server/net/NetworkPolicyManagerService$Dependencies;\n.super Ljava/lang/Object;\n"
                ".method a(Landroid/app/usage/NetworkStatsManager;Landroid/net/NetworkTemplate;JJI)Landroid/app/usage/NetworkStats;\n"
                "    .locals 2\n"
                "    invoke-static {}, Lcom/android/internal/hidden_from_bootclasspath/android/net/platform/flags/Flags;->useNetstatsPerQueryFlags()Z\n\n"
                "    move-result v1\n"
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
            (sdir / "com/android/server/stats/pull/StatsPullAtomService.smali").write_text(
                ".class public Lcom/android/server/stats/pull/StatsPullAtomService;\n.super Ljava/lang/Object;\n"
                ".method private getUidNetworkStatsSnapshotForTransportLocked(IZ)Landroid/net/NetworkStats;\n"
                "    .locals 2\n"
                "    new-instance v0, Landroid/net/NetworkTemplate$Builder;\n\n"
                "    invoke-direct {v0}, Landroid/net/NetworkTemplate$Builder;-><init>()V\n\n"
                "    invoke-virtual {v0, p1}, Landroid/net/NetworkTemplate$Builder;->setTransportType(I)Landroid/net/NetworkTemplate$Builder;\n\n"
                "    move-result-object v1\n"
                "    return-object v1\n"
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
            r = subprocess.run(
                [sys.executable, str(patcher), str(root)],
                env=dict(os.environ, ONEOS_A16CC_ABSENT_OK="1"),
                capture_output=True, text=True, check=True,
            )
            self.assertEqual("smali", r.stdout.strip())
            patched = deps.read_text()
            self.assertIn("useNetstatsPerQueryFlags: false", patched)
            self.assertIn("const/4 v1, 0x0", patched)
            self.assertIn("setPollOnOpen(Z)V", patched)

    def test_coloros17_and_warm_stage_wiring(self):
        bpg = (ROOT / "switcher/patches/a16_boot_phase_attribution.py").read_text()
        self.assertIn("System generic caller must set the Attribution tag", bpg)

        gs = (ROOT / "switcher/assets/guest_start.sh").read_text()
        self.assertIn("[ -e /system/framework/oplus-services.jar ] ||", gs)
        self.assertIn("rechal()", gs)
        self.assertIn("/sys/class/power_supply/battery/lcd", gs)
        self.assertIn("/data/oneos_warm_classpath", gs)

        sw = (ROOT / "switcher/assets/oneos_switch.sh").read_text()
        self.assertIn("files.stat.boot", sw)
        self.assertIn("--perf", sw)
        cfms_stub = (ROOT / "switcher/patches/OneOSCfmsStub.java").read_text()
        self.assertIn("vendor.oplus.hardware.performance.IPerformance/default", cfms_stub)
        self.assertIn("com.heytap.mall", sw)
        self.assertIn("ovl_early.sh", sw)
        self.assertIn("map unknown .* to default color mode", sw)

        gp = (ROOT / "switcher/assets/guest_prepare.sh").read_text()
        self.assertIn("wdog_feeder.pid", gp)
        self.assertIn("/system/bin/runcon u:r:bpfloader:s0", gp)
        self.assertIn("warm_cache/ld.config.guest.txt", gp)

        oroot = (ROOT / "app-android/app/src/full/assets/root/oneos_root.sh").read_text()
        self.assertIn('grep -q -F "$STAGE/"', oroot)
        stage_status = (ROOT / "app-android/core/root/src/main/kotlin/com/fahadali/oneos/core/root/StageStatus.kt").read_text()
        self.assertIn('"bring_watch.sh"', stage_status)
        self.assertIn('"guest_panel_fit.sh"', stage_status)

        import re
        runtime_block = stage_status.split("val RUNTIME = setOf(", 1)[1].split(")", 1)[0]
        runtime_names = re.findall(r'"([^"]+)"', runtime_block)
        self.assertGreaterEqual(len(runtime_names), 25)
        oroot_check = oroot.split("check_files()", 1)[1].split("check_raw()", 1)[0]
        sw_check = sw.split('for f in "$STAGE"/*', 1)[1].split("system.raw is verified once", 1)[0]
        for name in runtime_names:
            self.assertIn(name, oroot_check, f"oneos_root.sh missing RUNTIME entry {name}")
            self.assertIn(name, sw_check, f"oneos_switch.sh missing RUNTIME entry {name}")


if __name__ == "__main__":
    unittest.main()
