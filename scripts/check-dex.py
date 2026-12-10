"""Offline checks on a built framework jar that ART's verifier would reject.

- try/catch ranges that cover no instructions (start == end), which the smali
  patchers produce when they drop the only call inside a try block ("bad
  exception entry: startAddr=14 endAddr=14", run 26 lost system_server to it);
- a move-result that does not directly follow an invoke or filled-new-array,
  which a patcher leaves when it drops a call but not its result (run 40:
  "copyRes1 v4<- result0 type=Undefined", LockSettingsService rejected, and
  system_server died on the missing lock_settings service);
- an invoke-direct* to .<init>: whose receiver register currently holds a
  primitive constant (for example when a catch fallback reuses tmp == res and
  overwrites the new-instance register before <init>, which rejects the class
  at boot with VerifyError).

Usage: check-dex.py <jar> [...]   (needs dexdump from the SDK build-tools)
Exits 1 and lists the methods if anything is found.
"""
import glob, os, re, shutil, subprocess, sys, tempfile, zipfile, zlib

HDR_RX = re.compile(r"\|\[[0-9a-f]+\] (\S+)$")
INSN_RX = re.compile(r"\|([0-9a-f]+): (\S+)(?: (.*))?$")
TRY_RX = re.compile(r"^\s+0x([0-9a-f]+) - 0x([0-9a-f]+)\s*$")
CATCH_TGT_RX = re.compile(r"-> 0x([0-9a-f]+)\s*$")
RECV_RX = re.compile(r"^\{(v\d+)[, }.]")
BR_TGT_RX = re.compile(r"(?:^|, )([0-9a-f]{4,})(?:\s|$)")

CONST_SINGLE_OPS = frozenset(("const/4", "const/16", "const", "const/high16"))
CONST_WIDE_OPS = frozenset(("const-wide/16", "const-wide/32", "const-wide", "const-wide/high16"))
NO_FALLTHROUGH_OPS = frozenset((
    "goto", "goto/16", "goto/32",
    "return-void", "return", "return-object", "return-wide",
    "throw", "packed-switch", "sparse-switch",
))
READ_ONLY_FIRST_PREFIXES = (
    "if-", "iput", "sput", "aput", "monitor-", "fill-array-data",
    "return", "throw", "goto", "packed-switch", "sparse-switch",
    "invoke-", "filled-new-array", "nop",
)


def _next_reg(reg):
    return f"v{int(reg[1:]) + 1}" if reg.startswith("v") and reg[1:].isdigit() else None


def _is_wide_dest(op):
    if op in ("move-wide", "move-wide/from16", "move-wide/16", "move-result-wide",
              "iget-wide", "iget-wide-quick", "sget-wide", "aget-wide"):
        return True
    if "-to-long" in op or "-to-double" in op:
        return True
    return op.endswith(("-long", "-long/2addr", "-double", "-double/2addr"))


def _check_method(jar_base, dex_name, method, insns, targets, bad):
    if not method or not insns:
        return
    has_init = any(op in ("invoke-direct", "invoke-direct/range") and ";.<init>:(" in rest for _, op, rest in insns)
    if not has_init:
        return
    consts = set()
    for addr, op, rest in insns:
        if addr in targets:
            consts.clear()
        if op in ("invoke-direct", "invoke-direct/range") and ";.<init>:(" in rest:
            rm = RECV_RX.match(rest)
            if rm and rm.group(1) in consts:
                bad.append(f"{jar_base}:{dex_name}: {method} {op} {rm.group(1)} (primitive const) at 0x{addr}")
        if op in CONST_SINGLE_OPS:
            dest = rest.split(",", 1)[0].strip()
            if dest.startswith("v"):
                consts.add(dest)
        elif op in CONST_WIDE_OPS:
            dest = rest.split(",", 1)[0].strip()
            if dest.startswith("v"):
                consts.add(dest)
                nxt = _next_reg(dest)
                if nxt:
                    consts.add(nxt)
        elif not op.startswith(READ_ONLY_FIRST_PREFIXES):
            dest = rest.split(",", 1)[0].strip()
            if dest.startswith("v"):
                consts.discard(dest)
                if _is_wide_dest(op):
                    nxt = _next_reg(dest)
                    if nxt:
                        consts.discard(nxt)
        if op in NO_FALLTHROUGH_OPS:
            consts.clear()


sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or "/opt/android-sdk"
hits = sorted(glob.glob(os.path.join(sdk, "build-tools", "*", "dexdump*")))
dexdump = os.environ.get("DEXDUMP") or (hits[-1] if hits else (shutil.which("dexdump") or "/apex/com.android.art/bin/dexdump"))
if not dexdump or not os.path.exists(dexdump):
    sys.exit(f"check-dex: dexdump not found under {sdk}")
bad = []
for jar in sys.argv[1:]:
    jar_base = os.path.basename(jar)
    try:
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(jar) as z:
            for name in z.namelist():
                if not re.match(r"classes\d*\.dex$", name):
                    continue
                z.extract(name, tmp)
                dex_path = os.path.join(tmp, name)
                if os.name == "posix" and dexdump.lower().endswith(".exe"):
                    dex_path = subprocess.check_output(["wslpath", "-w", dex_path], text=True).strip()
                proc = subprocess.run([dexdump, "-d", dex_path], capture_output=True)
                if proc.returncode != 0:
                    err = proc.stderr.decode("utf-8", "replace").strip()
                    out_err = proc.stdout.decode("utf-8", "replace").strip()
                    msg = f"{jar_base}:{name}: dexdump failed (rc={proc.returncode}): {err or out_err}"
                    print(msg, file=sys.stderr)
                    bad.append(msg)
                    continue
                out = proc.stdout.decode("utf-8", "replace")
                method = None
                prev = None
                insns = []
                targets = set()
                for line in out.split("\n"):
                    if "|" in line:
                        m = HDR_RX.search(line)
                        if m:
                            _check_method(jar_base, name, method, insns, targets, bad)
                            method = m.group(1)
                            prev = None
                            insns = []
                            targets = set()
                            continue
                        m = INSN_RX.search(line)
                        if m:
                            addr, op, rest = m.group(1), m.group(2), m.group(3) or ""
                            if op.startswith("move-result") and not (prev or "").startswith(("invoke-", "filled-new-array")):
                                bad.append(f"{jar_base}:{name}: {method} {op} at 0x{addr} after {prev or 'nothing'}")
                            prev = op
                            insns.append((addr, op, rest))
                            if op.startswith(("goto", "if-")):
                                tm = BR_TGT_RX.search(rest.split(" // ", 1)[0])
                                if tm:
                                    targets.add(tm.group(1).lstrip("0").rjust(4, "0"))
                            continue
                    elif line.startswith("        0x"):
                        m = TRY_RX.match(line)
                        if m and m.group(1) == m.group(2):
                            bad.append(f"{jar_base}:{name}: {method} empty try range 0x{m.group(1)}")
                    elif "-> 0x" in line:
                        m = CATCH_TGT_RX.search(line)
                        if m:
                            targets.add(m.group(1).lstrip("0").rjust(4, "0"))
                    elif not line.strip() and method:
                        _check_method(jar_base, name, method, insns, targets, bad)
                        method = None
                        insns = []
                        targets = set()
                _check_method(jar_base, name, method, insns, targets, bad)
    except (OSError, EOFError, zipfile.BadZipFile, zlib.error, subprocess.CalledProcessError) as exc:
        msg = f"{jar_base}: {exc}"
        print(msg, file=sys.stderr)
        bad.append(msg)
for b in bad:
    print(b)
print(f"{len(bad)} empty try ranges, orphan move-results, or const <init> calls", file=sys.stderr)
sys.exit(1 if bad else 0)
