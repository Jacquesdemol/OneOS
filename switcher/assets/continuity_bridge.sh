#!/system/bin/sh
# OneOS Phase 2 — Continuity bridge (RF-03 Clipboard Bridge & RF-04 Wi-Fi Sync).
# Strictly stores ephemeral payloads under $STAGE/runtime (0700) with mode 0600,
# never in /sdcard or OneOS_Shared. Destroys payloads immediately on consume or TTL.
# POSIX sh (compatible with Android mksh, dash, and busybox ash).

set -u

CMD=${1:-}
STAGE=${2:-/data/local/tmp/oneos}
ARG3=${3:-}
ARG4=${4:-}

RT="$STAGE/runtime"
CLIP_FILE="$RT/clip.tmp"
CLIP_META="$RT/clip.meta"
WIFI_FILE="$RT/wifi_sync.tsv"
LOG="$STAGE/logs/phase2.log"
MAX_CLIP_BYTES=65536
DEFAULT_TTL=90

log_p2() {
    mkdir -p "$STAGE/logs" 2>/dev/null || true
    printf '%s [continuity] %s\n' "$(date '+%F %T')" "$1" >> "$LOG" 2>/dev/null || true
}

ensure_rt() {
    mkdir -p "$RT" 2>/dev/null || return 1
    chmod 0700 "$RT" 2>/dev/null || true
    return 0
}

wipe_file() {
    _f="$1"
    if [ -f "$_f" ] && [ ! -L "$_f" ]; then
        _sz=$(stat -c '%s' "$_f" 2>/dev/null || echo 0)
        if [ "${_sz:-0}" -gt 0 ] 2>/dev/null && command -v dd >/dev/null 2>&1; then
            [ "$_sz" -gt "$MAX_CLIP_BYTES" ] && _sz="$MAX_CLIP_BYTES"
            dd if=/dev/zero of="$_f" bs=1 count="$_sz" conv=notrunc >/dev/null 2>&1 || true
        fi
    fi
    rm -f "$_f" 2>/dev/null || true
}

clip_write() {
    # Reads plain text from stdin, truncates/refuses >64KB, writes 0600 with TTL meta.
    _ttl="${ARG3:-$DEFAULT_TTL}"
    case "$_ttl" in ''|*[!0-9]*) _ttl="$DEFAULT_TTL" ;; esac
    ensure_rt || exit 1
    _tmp="$RT/.clip.in.$$"
    (umask 077; head -c $((MAX_CLIP_BYTES + 1)) > "$_tmp") || { rm -f "$_tmp"; exit 1; }
    _sz=$(stat -c '%s' "$_tmp" 2>/dev/null || echo 0)
    if [ "$_sz" -eq 0 ]; then
        rm -f "$_tmp"
        exit 0
    fi
    if [ "$_sz" -gt "$MAX_CLIP_BYTES" ]; then
        wipe_file "$_tmp"
        log_p2 "clip-write skipped: payload exceeds ${MAX_CLIP_BYTES} bytes"
        exit 0
    fi
    chmod 0600 "$_tmp"
    mv -f "$_tmp" "$CLIP_FILE"
    (umask 077; printf '%s %s\n' "$(date +%s)" "$_ttl" > "$CLIP_META")
    chmod 0600 "$CLIP_META"
    log_p2 "clip-write ok: bytes=$_sz ttl=${_ttl}s"
}

clip_consume_print() {
    # Checks TTL; if valid prints plain text to stdout and immediately wipes staging files.
    if [ ! -f "$CLIP_FILE" ] || [ -L "$CLIP_FILE" ]; then
        wipe_file "$CLIP_META"
        exit 0
    fi
    _now=$(date +%s)
    _ts=0
    _ttl="$DEFAULT_TTL"
    if [ -f "$CLIP_META" ] && [ ! -L "$CLIP_META" ]; then
        read -r _ts _ttl < "$CLIP_META" 2>/dev/null || true
    fi
    case "$_ts" in ''|*[!0-9]*) _ts=0 ;; esac
    case "$_ttl" in ''|*[!0-9]*) _ttl="$DEFAULT_TTL" ;; esac
    if [ "$_ts" -le 0 ] || [ $((_now - _ts)) -gt "$_ttl" ]; then
        wipe_file "$CLIP_FILE"
        wipe_file "$CLIP_META"
        log_p2 "clip-consume expired (age=$((_now - _ts))s > ttl=${_ttl}s)"
        exit 0
    fi
    cat "$CLIP_FILE"
    wipe_file "$CLIP_FILE"
    wipe_file "$CLIP_META"
    log_p2 "clip-consume ok: staging wiped"
}

clip_sweep() {
    if [ ! -f "$CLIP_FILE" ] && [ ! -f "$CLIP_META" ]; then
        exit 0
    fi
    if [ "${ARG3:-}" = "--force" ]; then
        wipe_file "$CLIP_FILE"
        wipe_file "$CLIP_META"
        log_p2 "clip-sweep forced wipe"
        exit 0
    fi
    _now=$(date +%s)
    _ts=0
    _ttl="$DEFAULT_TTL"
    if [ -f "$CLIP_META" ] && [ ! -L "$CLIP_META" ]; then
        read -r _ts _ttl < "$CLIP_META" 2>/dev/null || true
    fi
    case "$_ts" in ''|*[!0-9]*) _ts=0 ;; esac
    case "$_ttl" in ''|*[!0-9]*) _ttl="$DEFAULT_TTL" ;; esac
    if [ "$_ts" -le 0 ] || [ $((_now - _ts)) -gt "$_ttl" ]; then
        wipe_file "$CLIP_FILE"
        wipe_file "$CLIP_META"
        log_p2 "clip-sweep expired payload wiped"
    fi
}

wifi_export() {
    # Parses Host WifiConfigStore.xml -> ephemeral 0600 TSV (ssid\tsec\tpass\thidden).
    # Supports only WPA2-PSK (wpa2), WPA3-SAE (wpa3), and Open (open); skips EAP/Enterprise.
    _src="${ARG3:-}"
    if [ -z "$_src" ]; then
        if [ -r /data/misc/apexdata/com.android.wifi/WifiConfigStore.xml ]; then
            _src=/data/misc/apexdata/com.android.wifi/WifiConfigStore.xml
        elif [ -r /data/misc/wifi/WifiConfigStore.xml ]; then
            _src=/data/misc/wifi/WifiConfigStore.xml
        fi
    fi
    if [ -z "$_src" ] || [ ! -r "$_src" ]; then
        log_p2 "wifi-export: WifiConfigStore.xml not readable"
        exit 0
    fi
    ensure_rt || exit 1
    _tmp="$RT/.wifi.out.$$"
    (
        umask 077
        awk '
        function unesc(s) {
            gsub(/&quot;/, "\"", s)
            gsub(/&apos;/, "\x27", s)
            gsub(/&lt;/, "<", s)
            gsub(/&gt;/, ">", s)
            gsub(/&amp;/, "&", s)
            return s
        }
        function strip_quotes(s) {
            if (length(s) >= 2 && substr(s, 1, 1) == "\"" && substr(s, length(s), 1) == "\"") {
                return substr(s, 2, length(s) - 2)
            }
            return s
        }
        function val_str(line,    p) {
            if (match(line, />[^<]*</)) {
                return unesc(substr(line, RSTART + 1, RLENGTH - 2))
            }
            return ""
        }
        function val_bool(line) {
            if (index(line, "value=\"true\"") > 0) return "1"
            return "0"
        }
        /<Network>/ { in_net=1; ssid=""; psk=""; hidden="0"; sec=""; skip=0; next }
        /<\/Network>/ {
            if (in_net && !skip && ssid != "") {
                if (sec == "wpa2" || sec == "wpa3") {
                    if (psk != "") printf "%s\t%s\t%s\t%s\n", ssid, sec, psk, hidden
                } else if (sec == "open") {
                    printf "%s\topen\t\t%s\n", ssid, hidden
                }
            }
            in_net=0; next
        }
        !in_net { next }
        /<string name="SSID">/ { ssid = strip_quotes(val_str($0)); gsub(/\t|\r|\n/, "", ssid); next }
        /<string name="PreSharedKey">/ { psk = strip_quotes(val_str($0)); gsub(/\t|\r|\n/, "", psk); next }
        /<boolean name="HiddenSSID"/ { hidden = val_bool($0); next }
        /<int name="SecurityType"/ || /SecurityType/ {
            if (index($0, "WPA_EAP") > 0 || index($0, "IEEE8021X") > 0 || index($0, "EAP") > 0) skip=1
        }
        /<byte-array name="AllowedKeyMgmt"/ || /<string name="KeyMgmt">/ {
            if (index($0, "WPA_EAP") > 0 || index($0, "IEEE8021X") > 0 || index($0, "SUITE_B") > 0) skip=1
            else if (index($0, "SAE") > 0) sec="wpa3"
            else if (index($0, "WPA_PSK") > 0 && sec == "") sec="wpa2"
            else if (index($0, "NONE") > 0 && sec == "") sec="open"
        }
        /<int name="SecurityType" value="2"/ { if (sec == "") sec="wpa2" }
        /<int name="SecurityType" value="4"/ { sec="wpa3" }
        /<int name="SecurityType" value="0"/ { if (sec == "") sec="open" }
        /<int name="SecurityType" value="3"/ || /<int name="SecurityType" value="5"/ { skip=1 }
        /<EnterpriseConfig>/ { skip=1 }
        ' "$_src" > "$_tmp"
    )
    _cnt=$(wc -l < "$_tmp" 2>/dev/null || echo 0)
    if [ "${_cnt:-0}" -gt 0 ]; then
        chmod 0600 "$_tmp"
        mv -f "$_tmp" "$WIFI_FILE"
        log_p2 "wifi-export ok: networks=$_cnt"
        printf 'networks=%s\n' "$_cnt"
    else
        wipe_file "$_tmp"
        log_p2 "wifi-export: 0 compatible networks found"
        printf 'networks=0\n'
    fi
}

wifi_apply_guest() {
    # Injects exported networks via `cmd wifi add-network` in the guest context,
    # wipes the ephemeral TSV immediately, and updates wifi_sync_done in config.json.
    # Optional arg4: prefix runner (e.g. "nsenter -t <pid> -m /system/bin/sh /data/oneos_genv.sh").
    if [ ! -f "$WIFI_FILE" ] || [ -L "$WIFI_FILE" ]; then
        exit 0
    fi
    _runner="${ARG3:-}"
    _ok=0
    _fail=0
    while IFS='	' read -r _ssid _sec _psk _hidden; do
        [ -n "$_ssid" ] || continue
        case "$_sec" in
            wpa2)
                [ -n "$_psk" ] || continue
                if [ "$_hidden" = "1" ]; then
                    $_runner /system/bin/cmd wifi add-network "$_ssid" wpa2 "$_psk" -h >/dev/null 2>&1 && _ok=$((_ok + 1)) || _fail=$((_fail + 1))
                else
                    $_runner /system/bin/cmd wifi add-network "$_ssid" wpa2 "$_psk" >/dev/null 2>&1 && _ok=$((_ok + 1)) || _fail=$((_fail + 1))
                fi
                ;;
            wpa3)
                [ -n "$_psk" ] || continue
                if [ "$_hidden" = "1" ]; then
                    $_runner /system/bin/cmd wifi add-network "$_ssid" wpa3 "$_psk" -h >/dev/null 2>&1 && _ok=$((_ok + 1)) || _fail=$((_fail + 1))
                else
                    $_runner /system/bin/cmd wifi add-network "$_ssid" wpa3 "$_psk" >/dev/null 2>&1 && _ok=$((_ok + 1)) || _fail=$((_fail + 1))
                fi
                ;;
            open)
                if [ "$_hidden" = "1" ]; then
                    $_runner /system/bin/cmd wifi add-network "$_ssid" open -h >/dev/null 2>&1 && _ok=$((_ok + 1)) || _fail=$((_fail + 1))
                else
                    $_runner /system/bin/cmd wifi add-network "$_ssid" open >/dev/null 2>&1 && _ok=$((_ok + 1)) || _fail=$((_fail + 1))
                fi
                ;;
        esac
    done < "$WIFI_FILE"
    wipe_file "$WIFI_FILE"
    if [ -f "$STAGE/guest_id.active" ]; then
        _gid=$(cat "$STAGE/guest_id.active" 2>/dev/null)
        _cfg="$STAGE/guests/$_gid/config.json"
        if [ -n "$_gid" ] && [ -f "$_cfg" ] && [ ! -L "$_cfg" ]; then
            sed 's/"wifi_sync_done": *false/"wifi_sync_done": true/' "$_cfg" > "$_cfg.tmp" && mv -f "$_cfg.tmp" "$_cfg"
        fi
    fi
    log_p2 "wifi-apply ok=$_ok fail=$_fail (staging wiped)"
    printf 'ok=%d fail=%d\n' "$_ok" "$_fail"
}

case "$CMD" in
    clip-write) clip_write ;;
    clip-consume) clip_consume_print ;;
    clip-sweep) clip_sweep ;;
    wifi-export) wifi_export ;;
    wifi-apply-guest) wifi_apply_guest ;;
    *)
        echo "usage: continuity_bridge.sh <clip-write|clip-consume|clip-sweep|wifi-export|wifi-apply-guest> <stage> [arg]" >&2
        exit 2
        ;;
esac
