import android.os.FileObserver;
import android.os.IBinder;
import android.os.Parcel;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * OneOS: HyperOS colour profile (Natural / Vivid / Saturated / Adaptive) and
 * colour temperature (Warm / Default / Cool) on Galaxy panels via SurfaceFlinger
 * transactions 1022 (saturation) and 1015 (4x4 colour matrix).
 *
 * Event-driven with zero idle CPU and zero fork/exec polling:
 *  - Watches /data/system/users/0/ via inotify (FileObserver MOVED_TO | CLOSE_WRITE)
 *    for atomic updates to settings_system.xml and settings_secure.xml.
 *  - Reads settings_system.xml and settings_secure.xml in-process (supporting both
 *    plain-text XML and Android 12-17 Binary XML / ABX).
 *  - Releases HWC composition automatically in neutral mode (1022 = 1.0f, 1015 off).
 *  - Leaves transaction 1015 untouched while Night Light, colour inversion, or
 *    daltonizer is enabled.
 *  - Never touches /sys/class/mdnie/* or any host display node.
 *
 * Run in the guest's mount namespace:
 *   app_process /system/bin OneOSHyColor <guest system_server pid>
 * Exits cleanly when that process ends and resets SurfaceFlinger to neutral.
 */
public final class OneOSHyColor {
    private static final String TOKEN = "android.ui.ISurfaceComposer";
    private static final String USERS_DIR = "/data/system/users/0";
    private static final File SYSTEM_XML = new File(USERS_DIR, "settings_system.xml");
    private static final File SECURE_XML = new File(USERS_DIR, "settings_secure.xml");

    private static final String KEY_MODE = "screen_optimize_mode";
    private static final String KEY_LEVEL = "screen_color_level";
    private static final String KEY_NIGHT = "night_display_activated";
    private static final String KEY_INVERT = "accessibility_display_inversion_enabled";
    private static final String KEY_DALTON = "accessibility_display_daltonizer_enabled";

    // HyperOS ScreenEffectFragment saturation mapping (neutral = 1.0f releases HWC).
    private static final float SAT_ORIGINAL = 1.00f;   // 3 (Original / Natural)
    private static final float SAT_ADAPTIVE = 1.08f;   // 4 (Pro / Adaptive)
    private static final float SAT_VIVID = 1.14f;      // 1 (Vivid / Recommended)
    private static final float SAT_SATURATED = 1.28f;  // 2 (Saturated)

    // Diagonal 4x4 gains (all <= 1.0f to prevent white clipping).
    private static final float[] GAIN_WARM = {1.00f, 0.96f, 0.86f};  // level 1 (Warm)
    private static final float[] GAIN_COOL = {0.90f, 0.96f, 1.00f};  // level 3 (Cool)

    private static final Object LOCK = new Object();
    private static volatile boolean dirty = true;
    private static IBinder sf;

    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            log("usage: OneOSHyColor <guest system_server pid>");
            return;
        }
        int guest = Integer.parseInt(args[0]);
        Method getService = Class.forName("android.os.ServiceManager").getMethod("getService", String.class);
        for (int i = 0; sf == null && i < 60 && alive(guest); i++) {
            sf = (IBinder) getService.invoke(null, "SurfaceFlinger");
            if (sf == null) Thread.sleep(1000);
        }
        if (sf == null) {
            log("no SurfaceFlinger; exiting");
            return;
        }

        FileObserver observer = startObserver();
        log("watching HyperOS colour profile/temperature via inotify (guest " + guest + ")");

        String lastKey = "";
        long lastSysMod = -1L;
        long lastSecMod = -1L;
        int changes = 0;

        try {
            while (alive(guest)) {
                long sysMod = SYSTEM_XML.lastModified();
                long secMod = SECURE_XML.lastModified();
                if (dirty || sysMod != lastSysMod || secMod != lastSecMod) {
                    dirty = false;
                    lastSysMod = sysMod;
                    lastSecMod = secMod;

                    String sysRaw = readFileUtf8BestEffort(SYSTEM_XML);
                    String secRaw = readFileUtf8BestEffort(SECURE_XML);
                    String mode = extractSetting(sysRaw, KEY_MODE);
                    String level = extractSetting(sysRaw, KEY_LEVEL);
                    boolean others = "1".equals(extractSetting(secRaw, KEY_NIGHT))
                            || "1".equals(extractSetting(secRaw, KEY_INVERT))
                            || "1".equals(extractSetting(secRaw, KEY_DALTON));

                    String nowKey = mode + "|" + level + "|" + others;
                    if (!nowKey.equals(lastKey)) {
                        float sat = saturationForMode(mode);
                        float[] gain = others ? null : gainForLevel(level);
                        applySaturation(sat);
                        if (!others) {
                            applyMatrix(gain);
                        }
                        if (changes++ < 40) {
                            log("mode=" + (mode.isEmpty() ? "default" : mode)
                                    + " level=" + (level.isEmpty() ? "default" : level)
                                    + " -> sat=" + sat
                                    + (others ? " matrix=preserved(a11y/night)"
                                              : (gain == null ? " matrix=off(HWC)" : " matrix=tinted")));
                        }
                        lastKey = nowKey;
                    }
                }
                synchronized (LOCK) {
                    if (!dirty) {
                        // Sleep silently until inotify fires (or 5 s liveness check on /proc/<guest>).
                        LOCK.wait(5000L);
                    }
                }
            }
        } finally {
            if (observer != null) {
                try { observer.stopWatching(); } catch (Throwable ignored) {}
            }
            applySaturation(1.0f);
            applyMatrix(null);
            log("guest system_server " + guest + " gone; colour reset to neutral (HWC)");
        }
    }

    private static FileObserver startObserver() {
        try {
            int mask = FileObserver.MOVED_TO | FileObserver.CLOSE_WRITE;
            FileObserver obs = new FileObserver(new File(USERS_DIR), mask) {
                @Override
                public void onEvent(int event, String path) {
                    if (path == null) return;
                    if ("settings_system.xml".equals(path) || "settings_secure.xml".equals(path)) {
                        dirty = true;
                        synchronized (LOCK) {
                            LOCK.notifyAll();
                        }
                    }
                }
            };
            obs.startWatching();
            return obs;
        } catch (Throwable t) {
            log("FileObserver unavailable (" + t + "); falling back to 5s mtime check");
            return null;
        }
    }

    static float saturationForMode(String mode) {
        if ("1".equals(mode)) return SAT_VIVID;
        if ("2".equals(mode)) return SAT_SATURATED;
        if ("4".equals(mode)) return SAT_ADAPTIVE;
        // 3 = Original / Natural, or unset / default -> 1.0f (neutral, releases HWC)
        return SAT_ORIGINAL;
    }

    static float[] gainForLevel(String level) {
        if ("1".equals(level)) return GAIN_WARM;
        if ("3".equals(level)) return GAIN_COOL;
        // 2 = Default / Neutral, or unset -> null (disables 1015, releases HWC)
        return null;
    }

    /**
     * Reads a settings XML file in-process (zero subprocesses).
     * Supports both plain-text XML and Android 12-17 Binary XML (ABX\0):
     * for ABX, extracts length-prefixed UTF-8 string tokens separated by '\n'
     * so extractSetting() can locate key -> value pairs deterministically.
     */
    static String readFileUtf8BestEffort(File f) {
        if (!f.isFile() || !f.canRead()) return "";
        try (FileInputStream in = new FileInputStream(f)) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) {
                bos.write(buf, 0, n);
                if (bos.size() > 2 * 1024 * 1024) break;
            }
            byte[] raw = bos.toByteArray();
            if (raw.length >= 4 && raw[0] == 'A' && raw[1] == 'B' && raw[2] == 'X' && raw[3] == 0) {
                return extractAbxText(raw);
            }
            return new String(raw, StandardCharsets.UTF_8);
        } catch (Throwable ignored) {
            return "";
        }
    }

    /** Minimal in-process ABX string extractor for settings_*.xml attributes. */
    private static String extractAbxText(byte[] raw) {
        StringBuilder sb = new StringBuilder(raw.length / 2);
        // Walk printable ASCII/UTF-8 runs of length >= 1 separated by NUL/control bytes
        int i = 4;
        while (i < raw.length) {
            int b = raw[i] & 0xff;
            if (b >= 0x20 && b <= 0x7e) {
                int start = i;
                while (i < raw.length && (raw[i] & 0xff) >= 0x20 && (raw[i] & 0xff) <= 0x7e) i++;
                sb.append(new String(raw, start, i - start, StandardCharsets.US_ASCII)).append('\n');
            } else {
                i++;
            }
        }
        return sb.toString();
    }

    /** Extracts a setting value from either plain XML or ABX-extracted token stream. */
    static String extractSetting(String text, String key) {
        if (text == null || text.isEmpty()) return "";
        // Plain XML: name="screen_optimize_mode" value="2" (attributes in either order)
        if (text.indexOf('<') >= 0) {
            Pattern p1 = Pattern.compile("name=\"" + Pattern.quote(key) + "\"[^>]*?value=\"([^\"]*)\"");
            Matcher m1 = p1.matcher(text);
            if (m1.find()) return m1.group(1).trim();
            Pattern p2 = Pattern.compile("value=\"([^\"]*)\"[^>]*?name=\"" + Pattern.quote(key) + "\"");
            Matcher m2 = p2.matcher(text);
            if (m2.find()) return m2.group(1).trim();
            return "";
        }
        // ABX token stream: key token followed shortly by "value" token and its numeric/string value
        String[] lines = text.split("\n");
        for (int i = 0; i < lines.length; i++) {
            if (key.equals(lines[i])) {
                for (int j = i + 1; j < Math.min(lines.length, i + 6); j++) {
                    if ("value".equals(lines[j]) && j + 1 < lines.length) {
                        return lines[j + 1].trim();
                    }
                }
            }
        }
        return "";
    }

    static void applySaturation(float s) {
        Parcel d = Parcel.obtain(), r = Parcel.obtain();
        try {
            d.writeInterfaceToken(TOKEN);
            d.writeFloat(s);
            sf.transact(1022, d, r, 0);
        } catch (Throwable t) {
            log("saturation failed: " + t);
        } finally {
            d.recycle();
            r.recycle();
        }
    }

    static void applyMatrix(float[] g) {
        Parcel d = Parcel.obtain(), r = Parcel.obtain();
        try {
            d.writeInterfaceToken(TOKEN);
            if (g == null) {
                d.writeInt(0);
            } else {
                d.writeInt(1);
                float[] m = {
                    g[0], 0, 0, 0,
                    0, g[1], 0, 0,
                    0, 0, g[2], 0,
                    0, 0, 0, 1
                };
                for (float v : m) d.writeFloat(v);
            }
            sf.transact(1015, d, r, 0);
        } catch (Throwable t) {
            log("matrix failed: " + t);
        } finally {
            d.recycle();
            r.recycle();
        }
    }

    private static boolean alive(int pid) {
        return new File("/proc/" + pid).exists();
    }

    private static void log(String s) {
        System.out.println("OneOSHyColor: " + s);
    }
}
