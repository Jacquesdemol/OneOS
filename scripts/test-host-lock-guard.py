#!/usr/bin/env python3
"""Host lock & QBT2608 fingerprint isolation guard tests for switcher scripts."""

from pathlib import Path
import unittest

REPO = Path(__file__).resolve().parent.parent
SWITCH_SH = REPO / "switcher" / "assets" / "oneos_switch.sh"
RETURN_SH = REPO / "switcher" / "assets" / "return_to_oneui.sh"
PREPARE_SH = REPO / "switcher" / "assets" / "guest_prepare.sh"
GUARDS_TXT = REPO / "app-android" / "packages" / "oneui95-a16.guards.txt"
COLOROS_GUARDS_TXT = REPO / "app-android" / "packages" / "coloros17-a16.guards.txt"


class HostLockGuardTests(unittest.TestCase):
    def test_oneos_switch_enforces_lock_and_biometric_isolation_guards(self) -> None:
        text = SWITCH_SH.read_text(encoding="utf-8")
        self.assertIn("HOST_LOCK_ACTIVE=0", text)
        self.assertIn("/data/system_de/0/spblob/*", text)
        self.assertIn("grep -q '<fingerprint[ >]' \"$p\"", text)
        self.assertIn("for t in gatekeeper weaver biometric; do", text)
        self.assertIn("grep -q '^# biometric-remove guard' \"$STAGE/guards.txt\"", text)
        self.assertIn("ONEOS_GUEST_BIOMETRICS=0", text)
        self.assertIn("export ONEOS_GUEST_BIOMETRICS", text)
        self.assertNotIn("locksettings clear", text)
        self.assertNotIn("fp_remove_all", text)

    def test_host_state_snapshots_lock_and_biometrics_on_switch_and_return(self) -> None:
        for path in (SWITCH_SH, RETURN_SH):
            text = path.read_text(encoding="utf-8")
            for p in (
                "/data/system_de/0/spblob",
                "/data/vendor_de/0/fpdata",
                "/data/system/locksettings.db",
                "/data/system/gatekeeper.*.key",
                "/data/system/users/0/settings_fingerprint*.xml",
            ):
                self.assertIn(p, text, f"{path.name} missing host_state path {p}")

    def test_guest_prepare_never_clears_host_lock_or_leaks_secrets(self) -> None:
        text = PREPARE_SH.read_text(encoding="utf-8")
        self.assertIn("One UI host locksettings/spblob untouched", text)
        self.assertNotIn("locksettings clear", text)

    def test_oneui95_a16_guards_declare_all_lock_isolation_tokens(self) -> None:
        text = GUARDS_TXT.read_text(encoding="utf-8")
        for token in ("gatekeeper", "weaver", "biometric"):
            self.assertRegex(text, rf"(?m)^#.*\b{token}\b")
        coloros_text = COLOROS_GUARDS_TXT.read_text(encoding="utf-8")
        self.assertIn("# biometric-remove guard", coloros_text)

    def test_return_to_oneui_stops_splash_and_passes_gate_c_on_locked_host_keyguard(self) -> None:
        import subprocess
        import tempfile

        text = RETURN_SH.read_text(encoding="utf-8")
        start = text.index("HOST_LOCK_CRED=0\n")
        end = text.index("\nexec 9<&-\n", start)
        gate_c = text[start:end]

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stop_flag = root / "boot_stop"
            fail_log = root / "failsafe.log"
            say_log = root / "say.log"
            proc_ss = root / "proc" / "1234"
            proc_ss.mkdir(parents=True)
            (proc_ss / "comm").write_text("system_server\n")
            spblob = root / "spblob"
            spblob.mkdir()
            (spblob / "123456.pwd").write_text("pwd")

            # Rewrite host paths to temp sandbox and execute Gate C loop with mock tools.
            snippet = (
                gate_c.replace("/proc/$ss/comm", f"{proc_ss}/comm")
                .replace("/data/system/gatekeeper.*.key", f"{root}/no_gk.*.key")
                .replace("/data/system_de/0/spblob/*.pwd", f"{spblob}/*.pwd")
                .replace("/data/system_de/0/spblob/*.weaver", f"{spblob}/*.weaver")
            )
            script = (
                f"ss=1234\n"
                f"SOAK=0\n"
                f"BB=$(command -v cat | xargs dirname >/dev/null && echo '')\n"
                f"sleep() {{ :; }}\n"
                f"cat() {{ /bin/cat \"$@\"; }}\n"
                f"grep() {{ /bin/grep \"$@\"; }}\n"
                f"getprop() {{\n"
                f"  case \"$1\" in\n"
                f"    init.svc.zygote) echo running ;;\n"
                f"    service.bootanim.exit) echo 1 ;;\n"
                f"  esac\n"
                f"}}\n"
                f"pidof() {{\n"
                f"  case \"$1\" in\n"
                f"    system_server) echo 1234 ;;\n"
                f"    com.android.systemui) echo 5678 ;;\n"
                f"  esac\n"
                f"}}\n"
                f"timeout() {{ shift 1; \"$@\"; }}\n"
                f"am() {{ echo RUNNING_LOCKED; }}\n"
                f"service() {{ echo 'Service window: found'; return 0; }}\n"
                f"oneos_boot_stop() {{ : > '{stop_flag}'; }}\n"
                f"say() {{ printf '%s\\n' \"$*\" >> '{say_log}'; }}\n"
                f"failsafe() {{ printf '%s\\n' \"$*\" >> '{fail_log}'; exit 99; }}\n"
                + snippet.replace('"$BB" cat', "cat").replace('"$BB" grep', "grep")
                + "\n"
            )
            res = subprocess.run(["sh", "-ec", script], capture_output=True, text=True)
            self.assertEqual(0, res.returncode, res.stderr + res.stdout)
            self.assertTrue(stop_flag.exists(), "return splash must stop when One UI Keyguard is ready in RUNNING_LOCKED")
            self.assertFalse(fail_log.exists(), "locked One UI host waiting for credential must not failsafe reboot")
            self.assertIn("Return splash: stopped (One UI Keyguard ready for lockscreen unlock)", say_log.read_text())


if __name__ == "__main__":
    unittest.main()
