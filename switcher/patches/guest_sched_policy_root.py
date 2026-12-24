#!/usr/bin/env python3
"""SchedulingPolicyService.requestPriority: also accept calls from uid 0.

The guest audioserver runs as root (guest_start.sh starts it from the takeover shell), and the stock check only
grants real-time priority to radio, bluetooth, audioserver and cameraserver (1001, 1002, 1041, 1047). Every
AudioFlinger request (FastMixer, FastCapture, the apps' AAudio/AudioTrack callback threads) was refused, so those
threads ran SCHED_OTHER and the speaker broke up whenever the UI was busy (One UI 9.5 beta 3 on the A36, 12-16).
Uid 0 is let through the same way as audioserver's own uid; the checks after it (priority 1..3, the thread belongs
to the calling pid) stay.

usage: guest_sched_policy_root.py <apktool decoded services directory>
"""

import re
import sys
from pathlib import Path

CLASS = Path("com/android/server/os/SchedulingPolicyService.smali")
METHOD = re.compile(r"(?ms)^\.method public (?:final )?requestPriority\(IIIZ\)I\n.*?^\.end method\n")
IS_PERMITTED_METHOD = re.compile(r"(?ms)^\.method [^\n]* isPermitted\(\)Z\n.*?^\.end method\n")
IS_PERMITTED_CALL = re.compile(r"Lcom/android/server/os/SchedulingPolicyService;->isPermitted\(\)Z")
SKIP = r"(?:\n|    \.(?:line \d+|local [^\n]*|end local [^\n]*|restart local [^\n]*|prologue)\n)*"
GET_CALLING_UID = re.compile(
    r"(?P<call>    invoke-static \{\}, Landroid/os/Binder;->getCallingUid\(\)I"
    + SKIP
    + r"    move-result (?P<reg>[vp]\d+)\n"
    + SKIP
    + r")"
)
UID_CONST = r"0x(?:3e9|3ea|411|417)"
MARK = "# OneOS: uid 0 (the guest audioserver)"


def _const_one(reg: str) -> str:
    if reg.startswith("v") and int(reg[1:]) <= 15:
        return f"const/4 {reg}, 0x1"
    return f"const/16 {reg}, 0x1"


def patch_is_permitted(source: str) -> str | None:
    pm = IS_PERMITTED_METHOD.search(source)
    if not pm:
        return None
    body = pm.group(0)
    gm = GET_CALLING_UID.search(body)
    if not gm:
        return None
    reg = gm.group("reg")
    insert = (
        f"    {MARK}\n"
        f"    if-nez {reg}, :oneos_sched_not_root\n\n"
        f"    {_const_one(reg)}\n\n"
        f"    return {reg}\n\n"
        f"    :oneos_sched_not_root\n"
    )
    new_body = body[: gm.end("call")] + insert + body[gm.end("call") :]
    return source[: pm.start()] + new_body + source[pm.end() :]


def patch_request_priority(body: str) -> str | None:
    gm = GET_CALLING_UID.search(body)
    if not gm:
        return None
    reg = gm.group("reg")
    tail_start = gm.end("call")
    tail = body[tail_start:]

    # 2a: const/16 <k>, 0x3e9|3ea|411|417 + if-eq <reg>, <k>, <label>
    m_ifeq = re.match(
        rf"(?P<rest>    const/16 (?P<k>[vp]\d+), {UID_CONST}\n{SKIP}    if-eq {re.escape(reg)}, (?P=k), (?P<label>:\w+)\n)",
        tail,
    )
    if m_ifeq:
        insert = f"    {MARK}\n    if-eqz {reg}, {m_ifeq.group('label')}\n\n"
        return body[:tail_start] + insert + tail

    # 2b: sparse-switch <reg>, <table>
    m_sw = re.match(rf"    sparse-switch {re.escape(reg)}, (?P<table>:\w+)\n", tail)
    if m_sw:
        table = m_sw.group("table")
        tm = re.search(
            rf"(?ms)^    {re.escape(table)}\n\s*\.sparse-switch\n(?P<entries>.*?)^\s*\.end sparse-switch\n",
            body,
        )
        if tm:
            em = re.search(rf"^\s*{UID_CONST}\s*->\s*(?P<label>:\w+)\s*$", tm.group("entries"), re.M)
            if em:
                insert = f"    {MARK}\n    if-eqz {reg}, {em.group('label')}\n\n"
                return body[:tail_start] + insert + tail

    # 2c: hoisted const/16 <k>, 0x3e9|3ea|411|417 earlier in body + if-eq <reg>, <k>, <label>
    m_hoist = re.match(rf"    if-eq {re.escape(reg)}, (?P<k>[vp]\d+), (?P<label>:\w+)\n", tail)
    if m_hoist:
        k = m_hoist.group("k")
        if re.search(rf"^\s*const/16 {re.escape(k)}, {UID_CONST}\s*$", body[:tail_start], re.M):
            insert = f"    {MARK}\n    if-eqz {reg}, {m_hoist.group('label')}\n\n"
            return body[:tail_start] + insert + tail

    # 2d: const/16 <k>, 0x3e9|3ea|411|417 + if-ne <reg>, <k>, <label> (fallthrough permitted)
    m_ifne = re.match(
        rf"(?P<rest>    const/16 (?P<k>[vp]\d+), {UID_CONST}\n{SKIP}    if-ne {re.escape(reg)}, (?P=k), :\w+\n)",
        tail,
    )
    if m_ifne:
        insert = f"    {MARK}\n    if-eqz {reg}, :oneos_sched_root_ok\n\n"
        after = m_ifne.end("rest")
        return body[:tail_start] + insert + tail[:after] + "\n    :oneos_sched_root_ok\n" + tail[after:]

    return None


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__.strip().splitlines()[-1])
    root = Path(sys.argv[1])
    matches = [d / CLASS for d in root.glob("smali*") if (d / CLASS).is_file()]
    if len(matches) != 1:
        raise SystemExit("expected exactly one SchedulingPolicyService class")
    path = matches[0]
    source = path.read_text()
    if MARK in source:
        print(path.relative_to(root).parts[0])
        return
    methods = list(METHOD.finditer(source))
    if len(methods) != 1:
        raise SystemExit("expected exactly one requestPriority(IIIZ)I")
    rp_match = methods[0]
    body = rp_match.group(0)

    # Case 1: separate isPermitted()Z method.
    if IS_PERMITTED_CALL.search(body) or (
        "Landroid/os/Binder;->getCallingUid()I" not in body and IS_PERMITTED_METHOD.search(source)
    ):
        patched = patch_is_permitted(source)
        if patched is not None:
            path.write_text(patched)
            print(path.relative_to(root).parts[0])
            return

    # Case 2: inlined check in requestPriority(IIIZ)I.
    new_body = patch_request_priority(body)
    if new_body is not None:
        path.write_text(source[: rp_match.start()] + new_body + source[rp_match.end() :])
        print(path.relative_to(root).parts[0])
        return

    print("--- requestPriority (first 80 lines) ---", file=sys.stderr)
    print("\n".join(body.splitlines()[:80]), file=sys.stderr)
    pm = IS_PERMITTED_METHOD.search(source)
    if pm:
        print("--- isPermitted (first 80 lines) ---", file=sys.stderr)
        print("\n".join(pm.group(0).splitlines()[:80]), file=sys.stderr)
    raise SystemExit("requestPriority: calling-uid check not found")


if __name__ == "__main__":
    main()
