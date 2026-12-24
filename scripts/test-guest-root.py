#!/usr/bin/env python3
"""Execute the actual native bundle parser on the build host with adversarial input.
Android privilege, ptrace and seccomp behavior still require a physical device.
"""
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "switcher/native/guest_root.c").read_text()

def function(name):
    start = SOURCE.index("static int " + name + "(")
    pos = SOURCE.index("{", start)
    depth = 1
    end = pos + 1
    while depth:
        depth += (SOURCE[end] == "{") - (SOURCE[end] == "}")
        end += 1
    return SOURCE[start:end]

def bundle(entries):
    data = bytearray(b"ONEOS1\n")
    for path, value in entries:
        name = path.encode()
        data += f"{len(name)} {len(value)} 4755\n".encode() + name + value
    return bytes(data) + b"0 0 0\n"

class NativeBundleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="oneos-native-test-")
        cls.binary = Path(cls.temp.name) / "unpack"
        source = Path(cls.temp.name) / "unpack.c"
        source.write_text("""#define _GNU_SOURCE
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>
""" + function("write_all") + function("unpack") + "\nint main(int n,char **v){return n==2?unpack(v[1]):1;}\n")
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(source), "-o", str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_parser(self, value, setup=None):
        with tempfile.TemporaryDirectory(prefix="oneos-extract-") as temp:
            root = Path(temp) / "module"
            root.mkdir()
            if setup:
                setup(root)
            result = subprocess.run([self.binary, root], input=value, capture_output=True)
            contents = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and not p.is_symlink()}
            modes = {str(p.relative_to(root)): stat.S_IMODE(p.stat().st_mode) for p in root.rglob("*") if p.is_file() and not p.is_symlink()}
            return result.returncode, contents, modes

    def test_extracts_files_without_executing_payload_or_setuid(self):
        code, files, modes = self.run_parser(bundle([("system/etc/example", b"payload"), ("customize.sh", b"exit 99")]))
        self.assertEqual(code, 0)
        self.assertEqual(files["system/etc/example"], b"payload")
        self.assertFalse(any(mode & 0o7000 for mode in modes.values()))

    def test_rejects_traversal_absolute_nul_and_empty_components(self):
        for path in ("../escape", "/tmp/escape", "system/../../escape", "a//b", "a/./b", "a/\0b"):
            with self.subTest(path=path):
                self.assertNotEqual(self.run_parser(bundle([(path, b"payload")]))[0], 0)

    def test_rejects_duplicate_and_truncated_entries(self):
        self.assertNotEqual(self.run_parser(bundle([("a", b"one"), ("a", b"two")]))[0], 0)
        self.assertNotEqual(self.run_parser(b"ONEOS1\n1 100 644\naonlythree")[0], 0)
        self.assertNotEqual(self.run_parser(bundle([]) + b"unexpected")[0], 0)

    def test_does_not_follow_directory_symlinks(self):
        with tempfile.TemporaryDirectory() as other:
            code, _, _ = self.run_parser(bundle([("link/escape", b"payload")]), lambda root: (root / "link").symlink_to(other))
            self.assertNotEqual(code, 0)
            self.assertFalse((Path(other) / "escape").exists())

    def test_bundled_framework_has_valid_normalized_layout(self):
        code, files, _ = self.run_parser((ROOT / "switcher/assets/guest_vector.bundle").read_bytes())
        self.assertEqual(code, 0)
        self.assertEqual(files[".oneos-framework"], b"vector")
        for name in ("daemon", "daemon.apk", "manager.apk", "framework/vector.dex", "zygisk/arm64-v8a.so", "bin/dex2oat64"):
            self.assertTrue(files[name], name)

class SystemUidListTest(unittest.TestCase):
    def test_native_manager_lists_shell_and_system_packages(self):
        start=SOURCE.index('static void list_apps(')
        end=SOURCE.index('/* Take exactly',start)
        with tempfile.TemporaryDirectory() as temporary:
            w=Path(temporary); packages=w/'packages.list'
            packages.write_text('android 1000\ncom.android.shell 2000\ncom.low 9999\ncom.normal 10001\ncom.fahadali.oneos.guest 10002\n')
            code='#include <stdio.h>\n#include <string.h>\n#include <unistd.h>\n'
            code+='#define PACKAGES "'+str(packages)+'"\n#define MANAGER "com.fahadali.oneos.guest"\n'
            code+='static int safe_package(const char *p) { return 1; }\nstatic int granted(const char *p,unsigned u) { return u==2000; }\n'
            code+=SOURCE[start:end]+'\nint main(void) { list_apps(1); return 0; }\n'
            source=w/'list.c';source.write_text(code);binary=w/'list'
            subprocess.run(['cc',str(source),'-o',str(binary)],check=True)
            rows=subprocess.check_output([str(binary)],text=True).splitlines()
            self.assertEqual(['android 1000 0','com.android.shell 2000 1','com.low 9999 0','com.normal 10001 0'],rows)


class GuestRootPtyAndCliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="gr-")
        cls.work = Path(cls.temp.name)
        cls.base = cls.work / "oneos"
        (cls.base / "run").mkdir(parents=True)
        cls.packages = cls.work / "packages.list"
        cls.packages.write_text(
            "com.termux 10123\n"
            "com.other 10456\n"
            "com.fahadali.oneos.guest 10999\n"
        )
        cls.binary = cls.work / "guest_root"
        subprocess.run(
            [
                "cc", "-O2", "-Wall", "-Wextra", "-Werror",
                f'-DBASE="{cls.base}"',
                f'-DPACKAGES="{cls.packages}"',
                str(ROOT / "switcher/native/guest_root.c"),
                "-o", str(cls.binary),
            ],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def _run_in_root_ns(self, script):
        cmd = ["python3", "-I", "-c", script, str(self.binary), str(self.base), str(self.packages)]
        if os.geteuid() != 0:
            probe = subprocess.run(["unshare", "-r", "true"], capture_output=True)
            if probe.returncode != 0:
                self.skipTest("unshare -r unavailable and not running as root")
            cmd = ["unshare", "-r", *cmd]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}")
        return result.stdout

    def test_cli_flags_exit_codes_cwd_and_grants(self):
        self.packages.write_text(
            "com.termux 10123\n"
            "com.other 10456\n"
            "com.fahadali.oneos.guest 10999\n"
        )
        grants = self.base / "grants"
        if grants.exists():
            grants.unlink()
        script = r'''
import os, subprocess, sys, tempfile, time
from pathlib import Path

binary, base, packages = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
sock = base / "run/su.sock"
if sock.exists():
    sock.unlink()

v = subprocess.run([binary, "-v"], capture_output=True, text=True, check=True)
assert v.stdout.strip() == "OneOS-KSU:1.0", v.stdout
V = subprocess.run([binary, "-V"], capture_output=True, text=True, check=True)
assert V.stdout.strip() == "10900", V.stdout

daemon = subprocess.Popen([binary, "--daemon"])
try:
    for _ in range(100):
        if sock.exists():
            break
        time.sleep(0.02)
    assert sock.exists(), "daemon socket not created"

    info = subprocess.run([binary, "--oneos-info"], capture_output=True, text=True, check=True)
    assert info.stdout.strip() == "OneOS guest root API 1 manager=com.fahadali.oneos.guest", info.stdout

    assert subprocess.run([binary, "-s", "/bin/sh", "-c", "true"]).returncode == 0
    assert subprocess.run([binary, "-s", "/bin/sh", "-c", "false"]).returncode == 1
    assert subprocess.run([binary, "-s", "/bin/sh", "-c", "exit 42"]).returncode == 42

    with tempfile.TemporaryDirectory(prefix="gr-cwd-") as cwd:
        r_keep = subprocess.run([binary, "-s", "/bin/sh", "-c", "pwd"], cwd=cwd, capture_output=True, text=True, check=True)
        assert r_keep.stdout.strip() == cwd, (r_keep.stdout, cwd)
        r_login = subprocess.run([binary, "-l", "-s", "/bin/sh", "-c", "pwd"], cwd=cwd, capture_output=True, text=True, check=True)
        assert r_login.stdout.strip() == "/", r_login.stdout
        r_dash = subprocess.run([binary, "-", "-s", "/bin/sh", "-c", "pwd"], cwd=cwd, capture_output=True, text=True, check=True)
        assert r_dash.stdout.strip() == "/", r_dash.stdout

    for extra in (["-mm"], ["-M"], ["--mount-master"], ["-p"], ["-m"], ["0"], ["root"]):
        r = subprocess.run([binary, *extra, "-s", "/bin/sh", "-c", "echo ok"], capture_output=True, text=True, check=True)
        assert r.stdout.strip() == "ok", (extra, r.stdout)

    r_join = subprocess.run([binary, "-s", "/bin/sh", "-c", "echo", "a", "b", "c"], capture_output=True, text=True, check=True)
    assert r_join.stdout.strip() == "a b c", r_join.stdout

    # Grants: survive package UID change, do not leak old UID to another package, revoke-all clears.
    assert subprocess.run([binary, "--oneos-grant", "com.termux"]).returncode == 0
    rows = subprocess.check_output([binary, "--oneos-list"], text=True).splitlines()
    assert "com.termux 10123 1" in rows and "com.other 10456 0" in rows, rows

    packages.write_text("com.termux 10777\ncom.other 10123\ncom.fahadali.oneos.guest 10999\n")
    rows = subprocess.check_output([binary, "--oneos-list"], text=True).splitlines()
    assert "com.termux 10777 1" in rows and "com.other 10123 0" in rows, rows

    # Revoking an already-uninstalled package succeeds.
    assert subprocess.run([binary, "--oneos-revoke", "com.uninstalled"]).returncode == 0

    assert subprocess.run([binary, "--oneos-revoke-all"]).returncode == 0
    rows = subprocess.check_output([binary, "--oneos-list"], text=True).splitlines()
    assert all(r.endswith(" 0") for r in rows), rows
finally:
    daemon.terminate()
    daemon.wait(timeout=5)
'''
        self._run_in_root_ns(script)

    def test_pty_interactive_shell_and_sigwinch(self):
        script = r'''
import fcntl, os, pty, select, signal, struct, subprocess, sys, termios, time
from pathlib import Path

binary, base = sys.argv[1], Path(sys.argv[2])
sock = base / "run/su.sock"
if sock.exists():
    sock.unlink()

shell = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
tty_cmd = "/usr/bin/tty" if os.path.exists("/usr/bin/tty") else "/bin/tty"
stty_cmd = "/usr/bin/stty" if os.path.exists("/usr/bin/stty") else "/bin/stty"

def set_winsz(fd, rows, cols):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

def read_until(fd, marker, timeout=5.0):
    buf = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r, _, _ = select.select([fd], [], [], 0.1)
        if r:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
            if marker in buf:
                return bytes(buf)
    return bytes(buf)

daemon = subprocess.Popen([binary, "--daemon"])
try:
    for _ in range(100):
        if sock.exists():
            break
        time.sleep(0.02)
    assert sock.exists(), "daemon socket not created"

    master, slave = pty.openpty()
    set_winsz(master, 24, 80)
    proc = subprocess.Popen(
        [binary, "-s", shell],
        stdin=slave, stdout=slave, stderr=slave,
        close_fds=True,
        start_new_session=True,
    )
    os.close(slave)
    try:
        # Use split quotes so the PTY echo does not prematurely match the output marker.
        os.write(master, f"{tty_cmd}; {stty_cmd} size; echo __REA''DY1__\n".encode())
        out1 = read_until(master, b"__READY1__").decode(errors="replace")
        assert "/dev/pts/" in out1, f"expected /dev/pts/ in {out1!r}"
        assert "24 80" in out1, f"expected initial 24 80 in {out1!r}"
        assert "Inappropriate ioctl for device" not in out1, out1
        assert "no job control" not in out1, out1

        # Resize and deliver SIGWINCH
        set_winsz(master, 42, 123)
        proc.send_signal(signal.SIGWINCH)
        time.sleep(0.15)
        os.write(master, f"{stty_cmd} size; echo __REA''DY2__\n".encode())
        out2 = read_until(master, b"__READY2__").decode(errors="replace")
        assert "42 123" in out2, f"expected resized 42 123 in {out2!r}"

        os.write(master, b"exit 0\n")
        assert proc.wait(timeout=5) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        os.close(master)
finally:
    daemon.terminate()
    daemon.wait(timeout=5)
'''
        self._run_in_root_ns(script)

    def test_allowed_follows_package_not_reused_uid(self):
        start = SOURCE.index("static int granted(")
        end = SOURCE.index("static int same_root(", start)
        code = (
            "#include <stdio.h>\n#include <string.h>\n"
            f'#define PACKAGES "{self.packages}"\n'
            f'#define GRANTS "{self.base / "grants"}"\n'
            + SOURCE[start:end]
            + "\nint main(void){"
            "printf(\"%d %d %d\\n\", allowed(0), allowed(10777), allowed(10123));"
            "return 0;}\n"
        )
        src = self.work / "allowed.c"
        bin_path = self.work / "allowed"
        src.write_text(code)
        self.packages.write_text("com.termux 10777\ncom.other 10123\n")
        (self.base / "grants").write_text("com.termux 10123\n")
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(src), "-o", str(bin_path)], check=True)
        out = subprocess.check_output([str(bin_path)], text=True).strip()
        self.assertEqual(out, "1 1 0")


if __name__ == "__main__":
    unittest.main()
