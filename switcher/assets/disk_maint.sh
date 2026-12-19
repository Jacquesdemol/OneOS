#!/system/bin/sh
# OneOS Phase 2 — Disk X-Ray & 1-tap maintenance (RF-02).
# POSIX sh (compatible with Android mksh, dash, and busybox ash).
# Usage:
#   disk_maint.sh stats <stage>
#   disk_maint.sh compact <stage>
#   disk_maint.sh clear-caches <stage> [--include-dalvik]
#   disk_maint.sh clear-logs <stage>

set -u

CMD=${1:-}
STAGE=${2:-/data/local/tmp/oneos}
OPT=${3:-}
LOG="$STAGE/logs/phase2.log"

log_p2() {
    mkdir -p "$STAGE/logs" 2>/dev/null || true
    printf '%s [disk_maint] %s\n' "$(date '+%F %T')" "$1" >> "$LOG" 2>/dev/null || true
}

du_kib() {
    if [ -e "$1" ]; then
        du -sk "$1" 2>/dev/null | awk 'NR==1 { print $1 + 0 }'
    else
        echo 0
    fi
}

file_real_bytes() {
    if [ -f "$1" ] && [ ! -L "$1" ]; then
        stat -c '%b %B' "$1" 2>/dev/null | awk '{ print ($1 + 0) * ($2 + 0) }'
    else
        echo 0
    fi
}

file_apparent_bytes() {
    if [ -f "$1" ] && [ ! -L "$1" ]; then
        stat -c '%s' "$1" 2>/dev/null | awk '{ print $1 + 0 }'
    else
        echo 0
    fi
}

sum_dir_kib() {
    _total=0
    for _p in "$@"; do
        if [ -e "$_p" ] && [ ! -L "$_p" ]; then
            _k=$(du_kib "$_p")
            _total=$((_total + _k))
        fi
    done
    echo "$_total"
}

stage_is_active() {
    if [ -f "$STAGE/persist_session.active" ]; then
        return 0
    fi
    if [ -r /proc/self/mountinfo ] && awk -v s="$STAGE" '$5 == s || index($5, s "/") == 1 { f=1 } END { exit !f }' /proc/self/mountinfo 2>/dev/null; then
        return 0
    fi
    if [ -r /proc/mounts ] && awk -v s="$STAGE" '$2 == s || index($2, s "/") == 1 { f=1 } END { exit !f }' /proc/mounts 2>/dev/null; then
        return 0
    fi
    return 1
}

punch_hole() {
    _f="$1"
    [ -f "$_f" ] && [ ! -L "$_f" ] || return 1
    if command -v fallocate >/dev/null 2>&1 && fallocate -d "$_f" 2>/dev/null; then
        return 0
    fi
    for _bb in /data/adb/ksu/bin/busybox /data/adb/ap/bin/busybox /data/adb/magisk/busybox; do
        if [ -x "$_bb" ] && "$_bb" --list 2>/dev/null | grep -q -x fallocate && "$_bb" fallocate -d "$_f" 2>/dev/null; then
            return 0
        fi
    done
    return 1
}

do_stats() {
    raw_real=$(file_real_bytes "$STAGE/system.raw")
    raw_app=$(file_apparent_bytes "$STAGE/system.raw")
    pay_real=0
    pay_app=0
    for _img in "$STAGE"/*_payload.img; do
        [ -f "$_img" ] && [ ! -L "$_img" ] || continue
        _r=$(file_real_bytes "$_img")
        _a=$(file_apparent_bytes "$_img")
        pay_real=$((pay_real + _r))
        pay_app=$((pay_app + _a))
    done

    dalvik_k=$(sum_dir_kib "$STAGE/data/dalvik-cache" "$STAGE/data/misc/apexdata/com.android.art/dalvik-cache")
    for _oat in "$STAGE"/data/app/*/*/oat "$STAGE"/data/app/*/oat; do
        [ -d "$_oat" ] && [ ! -L "$_oat" ] || continue
        dalvik_k=$((dalvik_k + $(du_kib "$_oat")))
    done

    app_k=$(du_kib "$STAGE/data/app")
    logs_k=$(sum_dir_kib "$STAGE/logs" "$STAGE/data/tombstones" "$STAGE/data/anr")
    cache_k=$(du_kib "$STAGE/data/cache")
    for _c in "$STAGE"/data/data/*/cache "$STAGE"/data/data/*/code_cache; do
        [ -d "$_c" ] && [ ! -L "$_c" ] || continue
        cache_k=$((cache_k + $(du_kib "$_c")))
    done

    active=0
    if stage_is_active; then active=1; fi

    dalvik_b=$((dalvik_k * 1024))
    app_b=$((app_k * 1024))
    logs_b=$((logs_k * 1024))
    cache_b=$((cache_k * 1024))
    reclaim_b=$((cache_b + logs_b))

    printf 'active=%d\n' "$active"
    printf 'raw_real_bytes=%s\n' "$raw_real"
    printf 'raw_apparent_bytes=%s\n' "$raw_app"
    printf 'payloads_real_bytes=%s\n' "$pay_real"
    printf 'payloads_apparent_bytes=%s\n' "$pay_app"
    printf 'dalvik_bytes=%s\n' "$dalvik_b"
    printf 'data_app_bytes=%s\n' "$app_b"
    printf 'logs_bytes=%s\n' "$logs_b"
    printf 'caches_bytes=%s\n' "$cache_b"
    printf 'reclaimable_bytes=%s\n' "$reclaim_b"
}

do_compact() {
    if stage_is_active; then
        echo "REFUSED: guest stage is active or mounted; stop/unmount the guest before compacting" >&2
        log_p2 "compact refused: stage active or mounted"
        exit 3
    fi
    before=0
    after=0
    touched=0
    for _img in "$STAGE/system.raw" "$STAGE"/*_payload.img; do
        [ -f "$_img" ] && [ ! -L "$_img" ] || continue
        _b=$(file_real_bytes "$_img")
        before=$((before + _b))
        if punch_hole "$_img"; then
            touched=$((touched + 1))
        fi
        _a=$(file_real_bytes "$_img")
        after=$((after + _a))
    done
    freed=$((before - after))
    [ "$freed" -lt 0 ] && freed=0
    log_p2 "compact done: touched=$touched before=$before after=$after freed=$freed"
    printf 'touched=%d\nbefore_bytes=%s\nafter_bytes=%s\nfreed_bytes=%s\n' "$touched" "$before" "$after" "$freed"
}

do_clear_caches() {
    if stage_is_active; then
        echo "REFUSED: guest stage is active or mounted; stop/unmount the guest before clearing caches" >&2
        log_p2 "clear-caches refused: stage active or mounted"
        exit 3
    fi
    freed_k=0
    if [ -d "$STAGE/data/cache" ] && [ ! -L "$STAGE/data/cache" ]; then
        freed_k=$((freed_k + $(du_kib "$STAGE/data/cache")))
        rm -rf "$STAGE/data/cache"/* 2>/dev/null || true
    fi
    for _c in "$STAGE"/data/data/*/cache "$STAGE"/data/data/*/code_cache; do
        [ -d "$_c" ] && [ ! -L "$_c" ] || continue
        freed_k=$((freed_k + $(du_kib "$_c")))
        rm -rf "$_c"/* 2>/dev/null || true
    done
    if [ "$OPT" = "--include-dalvik" ]; then
        for _d in "$STAGE/data/dalvik-cache" "$STAGE/data/misc/apexdata/com.android.art/dalvik-cache"; do
            [ -d "$_d" ] && [ ! -L "$_d" ] || continue
            freed_k=$((freed_k + $(du_kib "$_d")))
            rm -rf "$_d"/* 2>/dev/null || true
        done
        for _oat in "$STAGE"/data/app/*/*/oat "$STAGE"/data/app/*/oat; do
            [ -d "$_oat" ] && [ ! -L "$_oat" ] || continue
            freed_k=$((freed_k + $(du_kib "$_oat")))
            rm -rf "$_oat"/* 2>/dev/null || true
        done
    fi
    freed_b=$((freed_k * 1024))
    log_p2 "clear-caches done (opt=${OPT:-none}): freed=$freed_b"
    printf 'freed_bytes=%s\n' "$freed_b"
}

do_clear_logs() {
    freed_k=0
    for _d in "$STAGE/data/tombstones" "$STAGE/data/anr"; do
        [ -d "$_d" ] && [ ! -L "$_d" ] || continue
        freed_k=$((freed_k + $(du_kib "$_d")))
        rm -rf "$_d"/* 2>/dev/null || true
    done
    if [ -d "$STAGE/logs" ] && [ ! -L "$STAGE/logs" ]; then
        # Preserve the 2 most recent boot.log* files for diagnostics.
        _keep=0
        for _lf in $(ls -1t "$STAGE/logs"/boot.log* 2>/dev/null); do
            [ -f "$_lf" ] && [ ! -L "$_lf" ] || continue
            _keep=$((_keep + 1))
            if [ "$_keep" -gt 2 ]; then
                freed_k=$((freed_k + $(du_kib "$_lf")))
                rm -f "$_lf" 2>/dev/null || true
            fi
        done
        for _lf in "$STAGE/logs"/*; do
            [ -f "$_lf" ] && [ ! -L "$_lf" ] || continue
            case "${_lf##*/}" in
                boot.log*|phase2.log) continue ;;
                *)
                    freed_k=$((freed_k + $(du_kib "$_lf")))
                    rm -f "$_lf" 2>/dev/null || true
                    ;;
            esac
        done
    fi
    freed_b=$((freed_k * 1024))
    log_p2 "clear-logs done: freed=$freed_b"
    printf 'freed_bytes=%s\n' "$freed_b"
}

case "$CMD" in
    stats) do_stats ;;
    compact) do_compact ;;
    clear-caches) do_clear_caches ;;
    clear-logs) do_clear_logs ;;
    *)
        echo "usage: disk_maint.sh <stats|compact|clear-caches|clear-logs> <stage> [--include-dalvik]" >&2
        exit 2
        ;;
esac
