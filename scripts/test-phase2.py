#!/usr/bin/env python3
"""End-to-end invariant and functional tests for OneOS Phase 2 (RF-01..RF-08)."""
import os
import stat
import subprocess
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def must(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def run_sh(args, stdin_data: bytes | None = None):
    return subprocess.run(
        ["sh", *args],
        input=stdin_data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def test_disk_maint() -> None:
    script = os.path.join(ROOT, "switcher/assets/disk_maint.sh")
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, "logs"))
        os.makedirs(os.path.join(td, "data/cache"))
        os.makedirs(os.path.join(td, "data/tombstones"))
        os.makedirs(os.path.join(td, "data/data/com.example/cache"))
        # Sparse file with zeros to test fallocate -d / real vs apparent
        raw = os.path.join(td, "system.raw")
        with open(raw, "wb") as f:
            f.write(b"\x00" * (2 * 1024 * 1024))
        with open(os.path.join(td, "data/cache/tmp.bin"), "wb") as f:
            f.write(b"x" * 16384)
        for i in range(4):
            lf = os.path.join(td, f"logs/boot.log.0{i}")
            with open(lf, "w") as f:
                f.write(f"log {i}\n")
            os.utime(lf, (1700000000 + i * 10, 1700000000 + i * 10))
        with open(os.path.join(td, "data/tombstones/tombstone_00"), "w") as f:
            f.write("crash\n")

        r = run_sh([script, "stats", td])
        must(r.returncode == 0, f"stats failed: {r.stderr.decode()}")
        out = r.stdout.decode()
        must("active=0" in out and "raw_apparent_bytes=2097152" in out, f"bad stats: {out}")

        # Safety lock: refuse compact and clear-caches when persist_session.active exists
        active_flag = os.path.join(td, "persist_session.active")
        open(active_flag, "w").close()
        r_blk = run_sh([script, "compact", td])
        must(r_blk.returncode == 3, f"compact must refuse when active, got {r_blk.returncode}")
        r_blk2 = run_sh([script, "clear-caches", td])
        must(r_blk2.returncode == 3, f"clear-caches must refuse when active, got {r_blk2.returncode}")
        os.remove(active_flag)

        r_cmp = run_sh([script, "compact", td])
        must(r_cmp.returncode == 0, f"compact failed: {r_cmp.stderr.decode()}")

        r_cc = run_sh([script, "clear-caches", td])
        must(r_cc.returncode == 0, f"clear-caches failed: {r_cc.stderr.decode()}")
        must(not os.path.exists(os.path.join(td, "data/cache/tmp.bin")), "cache file must be deleted")

        r_cl = run_sh([script, "clear-logs", td])
        must(r_cl.returncode == 0, f"clear-logs failed: {r_cl.stderr.decode()}")
        kept = sorted(f for f in os.listdir(os.path.join(td, "logs")) if f.startswith("boot.log"))
        must(kept == ["boot.log.02", "boot.log.03"], f"expected 2 newest boot logs kept, got {kept}")
        must(not os.path.exists(os.path.join(td, "data/tombstones/tombstone_00")), "tombstone must be deleted")


def test_continuity_bridge() -> None:
    script = os.path.join(ROOT, "switcher/assets/continuity_bridge.sh")
    with tempfile.TemporaryDirectory() as td:
        # 1. Clipboard round-trip, strict 0600, wiped immediately after consume
        r = run_sh([script, "clip-write", td, "90"], stdin_data=b"2FA-123456")
        must(r.returncode == 0, f"clip-write failed: {r.stderr.decode()}")
        cf = os.path.join(td, "runtime/clip.tmp")
        must(os.path.isfile(cf), "clip.tmp missing")
        must(stat.S_IMODE(os.stat(cf).st_mode) == 0o600, "clip.tmp must be 0600")
        rc = run_sh([script, "clip-consume", td])
        must(rc.returncode == 0 and rc.stdout == b"2FA-123456", f"clip-consume mismatch: {rc.stdout!r}")
        must(not os.path.exists(cf), "clip.tmp must be wiped immediately after consume")

        # 2. Reject payload > 64 KB
        r_big = run_sh([script, "clip-write", td, "90"], stdin_data=b"A" * 70000)
        must(r_big.returncode == 0 and not os.path.exists(cf), "oversized clipboard must be rejected")

        # 3. Expire via TTL
        run_sh([script, "clip-write", td, "1"], stdin_data=b"ephemeral")
        time.sleep(2)
        rexp = run_sh([script, "clip-consume", td])
        must(rexp.stdout == b"" and not os.path.exists(cf), "expired clipboard must be wiped")

        # 4. Wi-Fi XML export filters WPA2/WPA3/Open and skips EAP
        xml = os.path.join(td, "WifiConfigStore.xml")
        with open(xml, "w") as f:
            f.write("""<WifiConfigStoreData>
<Network>
  <string name="SSID">&quot;HomeWiFi&quot;</string>
  <string name="PreSharedKey">&quot;secret123&quot;</string>
  <boolean name="HiddenSSID" value="false" />
  <int name="SecurityType" value="2" />
</Network>
<Network>
  <string name="SSID">&quot;OfficeEAP&quot;</string>
  <EnterpriseConfig></EnterpriseConfig>
  <int name="SecurityType" value="3" />
</Network>
<Network>
  <string name="SSID">&quot;Cafe&quot;</string>
  <boolean name="HiddenSSID" value="true" />
  <int name="SecurityType" value="0" />
</Network>
<Network>
  <string name="SSID">&quot;MeshSAE&quot;</string>
  <string name="PreSharedKey">&quot;sae-pass&quot;</string>
  <int name="SecurityType" value="4" />
</Network>
</WifiConfigStoreData>
""")
        rw = run_sh([script, "wifi-export", td, xml])
        must(rw.returncode == 0 and b"networks=3" in rw.stdout, f"wifi-export bad output: {rw.stdout!r} {rw.stderr.decode()}")
        wf = os.path.join(td, "runtime/wifi_sync.tsv")
        must(stat.S_IMODE(os.stat(wf).st_mode) == 0o600, "wifi_sync.tsv must be 0600")
        txt = open(wf).read()
        must("HomeWiFi\twpa2\tsecret123\t0" in txt, f"missing HomeWiFi in {txt}")
        must("Cafe\topen\t\t1" in txt, f"missing Cafe in {txt}")
        must("MeshSAE\twpa3\tsae-pass\t0" in txt, f"missing MeshSAE in {txt}")
        must("OfficeEAP" not in txt, "EAP network must be skipped")


def test_thermal_profile() -> None:
    script = os.path.join(ROOT, "switcher/assets/thermal_profile.sh")
    with tempfile.TemporaryDirectory() as td:
        for prof in ("cool_battery", "balanced", "performance"):
            ra = run_sh([script, "apply", prof, td])
            must(ra.returncode == 0, f"apply {prof} failed")
            rc = run_sh([script, "current", prof, td])
            must(rc.stdout.decode().strip() == prof, f"current mismatch for {prof}: {rc.stdout!r}")
            re_ = run_sh([script, "env", prof])
            must(f"PROFILE={prof}" in re_.stdout.decode(), f"env missing PROFILE={prof}")
        # Fallback unknown -> balanced
        run_sh([script, "apply", "bogus", td])
        rc = run_sh([script, "current", "x", td])
        must(rc.stdout.decode().strip() == "balanced", "unknown profile must fall back to balanced")


def test_static_wiring() -> None:
    gp = open(os.path.join(ROOT, "switcher/assets/guest_prepare.sh")).read()
    rt = open(os.path.join(ROOT, "switcher/assets/return_to_oneui.sh")).read()
    sw = open(os.path.join(ROOT, "switcher/assets/oneos_switch.sh")).read()
    bg = open(os.path.join(ROOT, "app-android/app/build.gradle.kts")).read()
    wf = open(os.path.join(ROOT, ".github/workflows/build-release.yml")).read()
    gm = open(os.path.join(ROOT, "app-android/guest/src/main/AndroidManifest.xml")).read()

    must("apk_ro_binds.list" in gp and "remount,ro,bind" in gp, "guest_prepare.sh must mount apk_only RO binds")
    must("apk_ro_binds.list" in rt and "clip-sweep" in rt, "return_to_oneui.sh must unmount RO binds and sweep clipboard")
    must("thermal_profile.active" in sw and "wifi-apply-guest" in sw, "oneos_switch.sh must hook thermal_profile & Wi-Fi sync")
    # Ensure no unescaped double quotes break out of the UIA="..." string (prevents mksh E2BIG).
    sw_lines = sw.splitlines()
    u_start = next(i for i, l in enumerate(sw_lines) if l == 'UIA="')
    u_end = next(i for i in range(u_start + 1, len(sw_lines)) if sw_lines[i] == '"')
    for i in range(u_start + 1, u_end):
        l = sw_lines[i]
        j = 0; in_sub = 0
        while j < len(l):
            if l[j] == '\\':
                j += 2; continue
            if l[j:j+2] == '$(':
                in_sub += 1; j += 2; continue
            if in_sub > 0:
                if l[j] == '(': in_sub += 1
                elif l[j] == ')': in_sub -= 1
                j += 1; continue
            must(l[j] != '"', f"oneos_switch.sh:{i+1}: unescaped double quote inside UIA string")
            j += 1
    for s in ("disk_maint.sh", "continuity_bridge.sh", "thermal_profile.sh"):
        must(s in bg, f"{s} must be registered in app/build.gradle.kts")
    must("softprops/action-gh-release@v2" in wf and "contents: write" in wf, "build-release.yml must publish to GitHub Releases")
    must("TelemetryOverlayService" in gm and "TelemetryTileService" in gm, "guest manifest must declare telemetry overlay and tile")


if __name__ == "__main__":
    test_disk_maint()
    test_continuity_bridge()
    test_thermal_profile()
    test_static_wiring()
    print("OK: all OneOS Phase 2 (RF-01..RF-08) functional & invariant checks passed")
