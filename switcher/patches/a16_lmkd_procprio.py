#!/usr/bin/env python3
"""
a16_lmkd_procprio: match Android 16 host lmkd LMK_PROCPRIO / LMK_PROCS_PRIO packet layouts.

Android 17 ProcessList sends:
  - setOomAdj(IIIZ)V (cmd=1, LMK_PROCPRIO): 0x18 bytes [1, pid, uid, oomadj, 0, ptype]
  - batchSetOomAdj(ArrayList)V (cmd=11, LMK_PROCS_PRIO): 4 + 20*N bytes (5 ints/proc:
    pid, uid, oomadj, 0, 0) in a 0x40 buffer.

A One UI 8 (Android 16) host lmkd expects:
  - LMK_PROCPRIO: 0x14 bytes [1, pid, uid, oomadj, ptype] (or 0x10 without ptype)
  - LMK_PROCS_PRIO: 4 + 16*N bytes (4 ints/proc: pid, uid, oomadj, ptype)

Because 5 ints/proc != 4 ints/proc, every batchSetOomAdj call misaligned subsequent entries
(generating "Invalid PROCPRIO oomadj argument", "Invalid PROCPRIO process type argument", and
"LMK_PROCS_PRIO received invalid packet format" ~7,000 times per session).

Usage: a16_lmkd_procprio.py <apktool -r dir>
"""
from pathlib import Path
import re
import sys

TARGET_SUFFIX = "/com/android/server/am/ProcessList.smali"
MARK = "    # OneOS: A16 host lmkd 4-int PROCPRIO/PROCS_PRIO layout (a16_lmkd_procprio.py)"

BATCH_RE = re.compile(
    r"(?P<head>\.method public static batchSetOomAdj\(Ljava/util/ArrayList;\)V\n"
    r".*?"
    r"    invoke-virtual \{(?P<buf>[pv]\d+), [pv]\d+\}, Ljava/nio/ByteBuffer;->putInt\(I\)Ljava/nio/ByteBuffer;\n+"
    r"(?:\s+\.line \d+\n+)?"
    r"    invoke-virtual \{(?P=buf), [pv]\d+\}, Ljava/nio/ByteBuffer;->putInt\(I\)Ljava/nio/ByteBuffer;\n+"
    r"(?:\s+\.line \d+\n+)?"
    r"    invoke-virtual \{(?P=buf), [pv]\d+\}, Ljava/nio/ByteBuffer;->putInt\(I\)Ljava/nio/ByteBuffer;\n+"
    r"(?:(?:\s+\.line \d+\n+)|(?:\s+const/4 [pv]\d+, 0x0\n+))*"
    r"    invoke-virtual \{(?P=buf), (?P<zero>[pv]\d+)\}, Ljava/nio/ByteBuffer;->putInt\(I\)Ljava/nio/ByteBuffer;\n+)"
    r"(?:\s+\.line \d+\n+)?"
    r"    invoke-virtual \{(?P=buf), (?P=zero)\}, Ljava/nio/ByteBuffer;->putInt\(I\)Ljava/nio/ByteBuffer;\n+"
    r"(?P<mid>(?:\s+\.line \d+\n+)?    add-int/lit8 (?P<cnt>[pv]\d+), (?P=cnt), 0x1\n"
    r".*?"
    r"    :cond_\w+\n)"
    r"(?P<write>    invoke-static \{(?P=buf), [pv]\d+\}, Lcom/android/server/am/ProcessList;->writeLmkd\(Ljava/nio/ByteBuffer;Ljava/nio/ByteBuffer;\)Z\n)",
    re.S,
)

SINGLE_RE = re.compile(
    r"(?P<head>\.method public static setOomAdj\(IIIZ\)V\n"
    r".*?)"
    r"    const/16 (?P<sbuf>[pv]\d+), 0x18\n"
    r"(?P<body>.*?"
    r"    invoke-virtual \{(?P=sbuf), p2\}, Ljava/nio/ByteBuffer;->putInt\(I\)Ljava/nio/ByteBuffer;\n+"
    r"(?:(?:\s+\.line \d+\n+)|(?:\s+const/4 (?P<sz>[pv]\d+), 0x0\n+))*)"
    r"    invoke-virtual \{(?P=sbuf), (?P=sz)\}, Ljava/nio/ByteBuffer;->putInt\(I\)Ljava/nio/ByteBuffer;\n+",
    re.S,
)


def patch_process_list(path: Path) -> bool:
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    if MARK in text:
        return False

    if "batchSetOomAdj(Ljava/util/ArrayList;)V" not in text:
        return False

    m_batch = BATCH_RE.search(text)
    if not m_batch:
        sys.exit("a16_lmkd_procprio: unexpected batchSetOomAdj(ArrayList)V smali shape")

    cnt_reg = m_batch.group("cnt")
    text = (
        text[:m_batch.start()]
        + m_batch.group("head")
        + MARK + "\n"
        + m_batch.group("mid")
        + f"    if-lez {cnt_reg}, :cond_oneos_empty_lmk_batch\n\n"
        + m_batch.group("write")
        + "\n    :cond_oneos_empty_lmk_batch\n"
        + text[m_batch.end():]
    )

    m_single = SINGLE_RE.search(text)
    if not m_single:
        sys.exit("a16_lmkd_procprio: unexpected setOomAdj(IIIZ)V smali shape")

    sbuf_reg = m_single.group("sbuf")
    text = (
        text[:m_single.start()]
        + m_single.group("head")
        + f"    const/16 {sbuf_reg}, 0x14\n"
        + m_single.group("body")
        + text[m_single.end():]
    )

    path.write_text(text, encoding="utf-8", errors="surrogateescape")
    return True


def main() -> int:
    if len(sys.argv) != 2:
        sys.exit("usage: a16_lmkd_procprio.py <apktool -r dir>")
    root = Path(sys.argv[1])
    if not root.is_dir():
        sys.exit(f"a16_lmkd_procprio: {root} is not a directory")

    changed_dirs = []
    for smali in sorted(root.rglob("ProcessList.smali")):
        rel = smali.relative_to(root)
        if rel.as_posix().endswith(TARGET_SUFFIX):
            if patch_process_list(smali):
                top = rel.parts[0]
                if top not in changed_dirs:
                    changed_dirs.append(top)

    if changed_dirs:
        print(" ".join(changed_dirs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
