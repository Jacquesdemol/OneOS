#!/system/bin/sh
# OneOS Phase 2 — Dynamic Thermal Profiles (RF-06).
# Replaces binary heat_cap on/off with 3 parameterized profiles:
#   cool_battery | balanced | performance
# Safe by design: never disables vendor thermal-engine or kernel shutdown zones.
# POSIX sh (compatible with Android mksh, dash, and busybox ash).

set -u

CMD=${1:-}
ARG2=${2:-}
STAGE=${3:-/data/local/tmp/oneos}
LOG="$STAGE/logs/phase2.log"

log_p2() {
    mkdir -p "$STAGE/logs" 2>/dev/null || true
    printf '%s [thermal_profile] %s\n' "$(date '+%F %T')" "$1" >> "$LOG" 2>/dev/null || true
}

normalize_profile() {
    case "$1" in
        cool_battery|balanced|performance) echo "$1" ;;
        *) echo "balanced" ;;
    esac
}

emit_env() {
    _p=$(normalize_profile "$1")
    case "$_p" in
        cool_battery)
            cat <<'EOF'
PROFILE=cool_battery
T1=39
T2=41
T3=43
HYST=2
MAX_HZ=60
DEX2OAT_THREADS=1
DEX2OAT_CPU=0-3
UXBOOST=0
L1=85; B1=70; G1=80; S1=70
L2=75; B2=55; G2=65; S2=60
L3=65; B3=45; G3=55; S3=45
EOF
            ;;
        performance)
            cat <<'EOF'
PROFILE=performance
T1=45
T2=47
T3=50
HYST=1.5
MAX_HZ=120
DEX2OAT_THREADS=2
DEX2OAT_CPU=0-7
UXBOOST=2
L1=100; B1=95; G1=100; S1=90
L2=95;  B2=85; G2=95;  S2=80
L3=85;  B3=70; G3=80;  S3=65
EOF
            ;;
        *)
            cat <<'EOF'
PROFILE=balanced
T1=43
T2=45
T3=48
HYST=2
MAX_HZ=120
DEX2OAT_THREADS=2
DEX2OAT_CPU=0-6
UXBOOST=1
L1=95; B1=85; G1=100; S1=80
L2=85; B2=70; G2=80;  S2=70
L3=75; B3=55; G3=65;  S3=50
EOF
            ;;
    esac
}

do_apply() {
    _p=$(normalize_profile "$ARG2")
    mkdir -p "$STAGE" 2>/dev/null || true
    printf '%s\n' "$_p" > "$STAGE/thermal_profile.active.tmp" &&
        chmod 0644 "$STAGE/thermal_profile.active.tmp" &&
        mv -f "$STAGE/thermal_profile.active.tmp" "$STAGE/thermal_profile.active"
    log_p2 "applied thermal profile=$_p"
    echo "thermal_profile=$_p"
}

do_current() {
    _f="$STAGE/thermal_profile.active"
    if [ -f "$_f" ] && [ ! -L "$_f" ]; then
        normalize_profile "$(cat "$_f" 2>/dev/null)"
    else
        echo "balanced"
    fi
}

case "$CMD" in
    apply) do_apply ;;
    env) emit_env "$ARG2" ;;
    current) do_current ;;
    *)
        echo "usage: thermal_profile.sh <apply|env|current> <cool_battery|balanced|performance> [stage]" >&2
        exit 2
        ;;
esac
