"""ColorOS's sound trigger on a phone with no sound-trigger HAL: give up, as AOSP does.

ColorOS's SoundTriggerModule.attachToHal has an OPPO branch for Qualcomm and MediaTek
platforms (Build.isQcomPlatform() / isMtkPlatform()): it creates the HAL in a loop and
catches every RuntimeException ("Failed to init SoundTriggerHal."), with no limit and no
pause, until a HAL comes. Two failure modes hit OneOS guests:
1. Exynos (no STHAL at all): lookup throws java.util.NoSuchElementException every ~2 ms
   on system_server's main thread until Watchdog kills system_server after 60 s.
2. Qualcomm with QTI ADSP hotword guard (guest_props.sh sets
   debug.soundtrigger_middleware.use_mock_hal=1): DefaultHalFactory.create() throws
   RuntimeException("Unknown HAL mock version: 1") expecting SoundTriggerMiddlewareImpl
   to catch it once and fall back to FakeHalFactory, or on missing/broken HIDL drivers
   DefaultHalFactory throws RuntimeException(RemoteException("driver is null")). Because
   neither is NoSuchElementException, ColorOS's attachToHal() spun forever at >100% CPU
   flooding logd until Watchdog killed system_server at 60s (9d5509dc on S22 Ultra).

The catch now rethrows immediately on NoSuchElementException or when
debug.soundtrigger_middleware.use_mock_hal != 0 (so FakeHalFactory serves immediately
with zero log spam), and caps any remaining RuntimeException retries at 5 attempts so
missing/broken HALs can never wedge system_server's main thread.

Prints the smali_* directories it changed; nothing when the image has no such branch
(AOSP, Pixel). Fails if the branch is there but not in the form this was written for.

Usage: oplus_soundtrigger_no_hal.py <apktool decoded services.jar dir>
"""
import os
import re
import sys

REL = os.path.join("com", "android", "server", "soundtrigger_middleware", "SoundTriggerModule.smali")
MSG = '"Failed to init SoundTriggerHal."'
MOCK_PROP = '"debug.soundtrigger_middleware.use_mock_hal"'
MARK = "oplus_soundtrigger_no_hal"


def fail(msg):
    sys.exit("oplus_soundtrigger_no_hal: " + msg)


def main():
    if len(sys.argv) != 2:
        fail(__doc__)
    root = sys.argv[1]
    hits = [d for d in sorted(os.listdir(root)) if d.startswith("smali") and os.path.isfile(os.path.join(root, d, REL))]
    if not hits:
        return
    if len(hits) != 1:
        fail("SoundTriggerModule in %d dex dirs" % len(hits))
    d = hits[0]
    p = os.path.join(root, d, REL)
    t = open(p, encoding="utf-8").read()
    if MSG not in t:
        return  # AOSP's attachToHal: nothing retries
    ms = list(re.finditer(r"^\.method private attachToHal\(\)V\n(.*?)^\.end method\n", t, re.M | re.S))
    if len(ms) != 1:
        fail("attachToHal()V found %d times" % len(ms))
    body = ms[0].group(1)
    if MARK in t or MOCK_PROP in body:
        fail("already patched")
    if body.count(MSG) != 1:
        fail("the retry message is in attachToHal %d times" % body.count(MSG))
    if re.search(r"/range\b", body):
        fail("attachToHal contains unexpected /range invocation")
    lm = re.match(r"(\s*\.locals\s+(\d+)\n)", body)
    if not lm:
        fail("no .locals declaration in attachToHal")
    orig_locals = int(lm.group(2))
    if orig_locals < 4 or orig_locals > 14:
        fail("attachToHal .locals %d outside safe 4..14 range" % orig_locals)
    new_locals = orig_locals + 1
    retry_reg = "v%d" % orig_locals

    # Match both unpatched attachToHal() and v1-patched (NoSuchElementException-only, stripped comments).
    v1_guard = (
        r"(?:\s*instance-of v\d+, v\d+, Ljava/util/NoSuchElementException;\n+"
        r"\s*if-eqz v\d+, :[A-Za-z0-9_]+\n+"
        r"\s*throw v\d+\n+"
        r"\s*:[A-Za-z0-9_]+\n)?"
    )
    pat = re.compile(
        r"(^\s*move-exception (v\d+)\n(?:\s*\.local [^\n]*\n|\s*\.line \d+\n|\s*\n)*)"
        + v1_guard
        + r"(\s*const-string (v\d+), " + re.escape(MSG) + r"\n)",
        re.M,
    )
    mm = list(pat.finditer(body))
    if len(mm) != 1:
        fail("the catch with the retry message is not the code this was written for (%d matches)" % len(mm))
    m = mm[0]
    exc, tmp = m.group(2), m.group(4)
    if exc == tmp:
        fail("the exception and the message share a register")
    after = body[m.end():]
    lm_w = re.match(r"(?:\s*\.line \d+\n|\s*\n)*\s*invoke-static \{(\w+), %s, %s\}, Landroid/util/Log;->w\(" % (tmp, exc), after)
    if not lm_w:
        fail("the retry message is not logged with the caught exception")
    tag_reg = lm_w.group(1)
    used = {exc, tmp, tag_reg}
    tmp2_candidates = ["v%d" % i for i in range(orig_locals) if ("v%d" % i) not in used]
    if not tmp2_candidates:
        fail("no spare local register in catch block")
    tmp2 = tmp2_candidates[0]

    ins = ("    # OneOS (patches/%s.py): no sound-trigger HAL (NoSuchElementException), mock HAL requested\n"
           "    # (use_mock_hal != 0), or HAL still failing after 5 retries: give up cleanly so\n"
           "    # SoundTriggerMiddlewareImpl catches it without wedging system_server's main thread.\n"
           "    instance-of %s, %s, Ljava/util/NoSuchElementException;\n\n"
           "    if-nez %s, :%s_throw\n\n"
           "    const-string %s, %s\n\n"
           "    const/4 %s, 0x0\n\n"
           "    invoke-static {%s, %s}, Landroid/os/SystemProperties;->getInt(Ljava/lang/String;I)I\n\n"
           "    move-result %s\n\n"
           "    if-nez %s, :%s_throw\n\n"
           "    add-int/lit8 %s, %s, 0x1\n\n"
           "    const/4 %s, 0x5\n\n"
           "    if-le %s, %s, :%s_retry\n\n"
           "    :%s_throw\n"
           "    throw %s\n\n"
           "    :%s_retry\n" % (
               MARK,
               tmp, exc,
               tmp, MARK,
               tmp, MOCK_PROP,
               tmp2,
               tmp, tmp2,
               tmp,
               tmp, MARK,
               retry_reg, retry_reg,
               tmp,
               retry_reg, tmp, MARK,
               MARK,
               exc,
               MARK,
           ))
    body = body[:m.end(1)] + ins + body[m.start(3):]
    body = ("    .locals %d\n\n    const/4 %s, 0x0\n" % (new_locals, retry_reg)) + body[lm.end():]
    t = t[:ms[0].start(1)] + body + t[ms[0].end(1):]
    open(p, "w", encoding="utf-8").write(t)
    print("oplus_soundtrigger_no_hal: %s/%s: attachToHal gives up on no/mock HAL or >5 retries" % (d, REL), file=sys.stderr)
    print(d)


if __name__ == "__main__":
    main()
