#!/system/bin/sh
# OneOS TrebleDroid GSI installer (MVP: RisingOS Revived 9.0 | A17 QPR2 | 2026-12-07).
# Transforms a local or GitHub Release GSI (.img.xz, .img.gz, .img, .zip) into an
# isolated guest slot under $STAGE/guests/<name>/ (default $STAGE=/data/local/tmp/oneos).
# Never writes to /dev/block/by-name/*, fastboot, vbmeta, or host partitions.
#
# Verified default release assets (Doze-off/Rising-revived_treble @ 2026-12-07):
#   VANILLA (~1.11 GiB, recommended for first MVP boot):
#     RisingOS-9.0-GSI_treble_arm64-ab-VANILLA-20261207.img.xz
#   GAPPS (~1.58 GiB):
#     RisingOS-9.0-GSI_treble_arm64-ab-GAPPS-20261207.img.xz
#
# Usage:
#   gsi_install.sh --file <path> --name <guest_id> [--stage <dir>] [--no-mount] [--skip-fsck] [--extract-apex]
#   gsi_install.sh --github-tag <tag> [--repo Doze-off/Rising-revived_treble] [--variant vanilla|gapps] --name <guest_id> [--stage <dir>]
#   gsi_install.sh --inspect <img_path>
#   gsi_install.sh --list [--stage <dir>]
#   gsi_install.sh --export-summary <out_file> [--stage <dir>]
#   gsi_install.sh --activate <guest_id> [--stage <dir>]
set -eu

DEFAULT_REPO="Doze-off/Rising-revived_treble"
DEFAULT_TAG="2026-12-07"
DEFAULT_VARIANT="vanilla"
STAGE="/data/local/tmp/oneos"
MODE=""
SRC_FILE=""
SRC_URL=""
GH_REPO="$DEFAULT_REPO"
GH_TAG=""
VARIANT="$DEFAULT_VARIANT"
GUEST_NAME=""
OUT_FILE=""
NO_MOUNT=0
SKIP_FSCK=0
EXTRACT_APEX=1
CHECK_SPACE_ONLY=0
TMP_MNT=""
TMP_LOOP=""
TMP_DL=""

say() { printf '%s\n' "$*"; }
info() { say "@@INFO $*"; }
step() { say "@@STEP $*"; }
die() { say "@@ERR $*"; exit 1; }

find_bb() {
    for c in /data/adb/ksu/bin/busybox /data/adb/ap/bin/busybox /data/adb/magisk/busybox; do
        [ -x "$c" ] && { printf '%s\n' "$c"; return 0; }
    done
    command -v busybox 2>/dev/null || true
}

BB="$(find_bb)"

find_tool() {
    t="$1"
    if [ -x "$STAGE/$t" ]; then printf '%s\n' "$STAGE/$t"; return 0; fi
    if [ -x "$STAGE/bin/$t" ]; then printf '%s\n' "$STAGE/bin/$t"; return 0; fi
    script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
    if [ -x "$script_dir/$t" ]; then printf '%s\n' "$script_dir/$t"; return 0; fi
    command -v "$t" 2>/dev/null || true
}

sanitize_name() {
    printf '%s' "$1" | tr 'A-Z ' 'a-z-' | tr -cd 'a-z0-9._-' | sed 's/^[._-]*//; s/[._-]*$//' | cut -c1-48
}

json_esc() {
    printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g' | tr -d '\r\n'
}

cleanup() {
    if [ -n "$TMP_MNT" ] && [ -d "$TMP_MNT" ]; then
        if [ -n "$BB" ]; then "$BB" umount -l "$TMP_MNT" 2>/dev/null || true; else umount -l "$TMP_MNT" 2>/dev/null || true; fi
        rmdir "$TMP_MNT" 2>/dev/null || true
    fi
    if [ -n "$TMP_LOOP" ]; then
        if [ -n "$BB" ]; then "$BB" losetup -d "$TMP_LOOP" 2>/dev/null || true; else losetup -d "$TMP_LOOP" 2>/dev/null || true; fi
    fi
    if [ -n "$TMP_DL" ] && [ -f "$TMP_DL" ]; then
        rm -f "$TMP_DL" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

read_magic_hex() {
    f="$1"; off="$2"; len="$3"
    od -An -tx1 -j "$off" -N "$len" "$f" 2>/dev/null | tr -d ' \n\t'
}

is_sparse() {
    [ "$(read_magic_hex "$1" 0 4)" = "3aff26ed" ]
}

detect_fs() {
    f="$1"
    m_erofs=$(read_magic_hex "$f" 1024 4)
    if [ "$m_erofs" = "e2e1f5e0" ]; then
        printf 'erofs\n'
        return 0
    fi
    m_ext4=$(read_magic_hex "$f" 1080 2)
    if [ "$m_ext4" = "53ef" ]; then
        printf 'ext4\n'
        return 0
    fi
    printf 'unknown\n'
    return 1
}

file_bytes() {
    if stat -c %s "$1" >/dev/null 2>&1; then
        stat -c %s "$1"
    else
        wc -c < "$1" | tr -d ' '
    fi
}

free_kb() {
    d="$1"
    [ -d "$d" ] || d=$(dirname "$d")
    df -Pk "$d" 2>/dev/null | awk 'NR==2 {print $4}' | tr -d ' \r'
}

prop_get() {
    file="$1"; key="$2"
    [ -f "$file" ] || return 0
    sed -n "s/^${key}=//p" "$file" 2>/dev/null | tail -n 1 | tr -d '\r'
}

do_inspect() {
    f="$1"
    [ -f "$f" ] && [ ! -L "$f" ] || die "image not found: $f"
    sz=$(file_bytes "$f")
    sparse=0
    is_sparse "$f" && sparse=1
    fs="n/a"
    if [ "$sparse" = 0 ]; then
        fs=$(detect_fs "$f" || true)
    fi
    say "path=$f"
    say "bytes=$sz"
    say "sparse=$sparse"
    say "fs_type=$fs"
    exit 0
}

do_list() {
    gdir="$STAGE/guests"
    if [ ! -d "$gdir" ]; then
        say "@@OK list 0"
        exit 0
    fi
    n=0
    for d in "$gdir"/*; do
        [ -d "$d" ] && [ ! -L "$d" ] && [ -f "$d/guest.json" ] && [ ! -L "$d/guest.json" ] || continue
        id=${d##*/}
        fs=$(sed -n 's/.*"fs_type": *"\([^"]*\)".*/\1/p' "$d/guest.json" | head -n 1)
        rel=$(sed -n 's/.*"release_version": *"\([^"]*\)".*/\1/p' "$d/guest.json" | head -n 1)
        sdk=$(sed -n 's/.*"sdk_version": *"\([^"]*\)".*/\1/p' "$d/guest.json" | head -n 1)
        fam=$(sed -n 's/.*"rom_family": *"\([^"]*\)".*/\1/p' "$d/guest.json" | head -n 1)
        say "@@GUEST $id $fam $fs $rel $sdk"
        n=$((n + 1))
    done
    say "@@OK list $n"
    exit 0
}

do_export_summary() {
    out="$1"
    src=""
    if [ -f "$STAGE/logs/gsi_latest/boot_summary.txt" ] && [ ! -L "$STAGE/logs/gsi_latest/boot_summary.txt" ]; then
        src="$STAGE/logs/gsi_latest/boot_summary.txt"
    else
        latest=$(ls -1dt "$STAGE"/logs/rising_* "$STAGE"/data/oneos_gsi_logs/rising_* 2>/dev/null | head -n 1 || true)
        [ -n "$latest" ] && [ -f "$latest/boot_summary.txt" ] && src="$latest/boot_summary.txt"
    fi
    [ -n "$src" ] || die "no boot_summary.txt found under $STAGE"
    cp -f "$src" "$out"
    chmod 644 "$out" 2>/dev/null || true
    say "@@OK export $out"
    exit 0
}

download_release() {
    repo="$1"; tag="$2"; variant="$3"; dest="$4"
    case "$repo" in
        */*) ;;
        *) die "invalid repo format (expected owner/repo): $repo" ;;
    esac
    case "$tag" in
        ''|*[!A-Za-z0-9._-]*) die "invalid release tag: $tag" ;;
    esac
    api="https://api.github.com/repos/${repo}/releases/tags/${tag}"
    info "Querying GitHub Release API: $api"
    json=""
    if command -v curl >/dev/null 2>&1; then
        json=$(curl -fsSL --max-time 30 "$api") || die "failed to fetch release metadata from $api"
    elif command -v wget >/dev/null 2>&1; then
        json=$(wget -qO- "$api") || die "failed to fetch release metadata from $api"
    else
        die "neither curl nor wget is available to download the release"
    fi

    want_pat="VANILLA"
    case "$variant" in
        gapps|GAPPS) want_pat="GAPPS" ;;
        vanilla|VANILLA) want_pat="VANILLA" ;;
        *) die "unknown variant '$variant' (expected vanilla or gapps)" ;;
    esac

    dl_url=$(printf '%s' "$json" | tr ',' '\n' | sed -n 's/.*"browser_download_url": *"\(https:\/\/[^"]*\)".*/\1/p' | grep -i "$want_pat" | head -n 1 || true)
    if [ -z "$dl_url" ]; then
        dl_url=$(printf '%s' "$json" | tr ',' '\n' | sed -n 's/.*"browser_download_url": *"\(https:\/\/[^"]*\)".*/\1/p' | grep -E '\.(img\.xz|img\.gz|img|zip)$' | head -n 1 || true)
    fi
    [ -n "$dl_url" ] || die "no matching GSI asset found for variant=$variant in $repo@$tag"
    asset_name=${dl_url##*/}
    case "$asset_name" in
        *.img.xz|*.img.gz|*.img|*.zip) ;;
        *) die "unexpected asset filename: $asset_name" ;;
    esac
    out_path="$dest/$asset_name"
    info "Downloading $asset_name (resumable)"
    if command -v curl >/dev/null 2>&1; then
        curl -fL -C - --retry 3 -o "$out_path" "$dl_url" || die "download failed: $dl_url"
    else
        wget -c -O "$out_path" "$dl_url" || die "download failed: $dl_url"
    fi
    SRC_FILE="$out_path"
}

decompress_stream() {
    src="$1"; dst="$2"
    low=$(printf '%s' "$src" | tr 'A-Z' 'a-z')
    case "$low" in
        *.img.xz|*.xz)
            xz_bin=$(find_tool xz)
            if [ -n "$xz_bin" ]; then
                "$xz_bin" -dc "$src" > "$dst"
            elif [ -n "$BB" ] && "$BB" xzcat --help >/dev/null 2>&1; then
                "$BB" xzcat "$src" > "$dst"
            elif command -v unxz >/dev/null 2>&1; then
                unxz -c "$src" > "$dst"
            else
                die "missing xz/xzcat/unxz binary required to extract .img.xz"
            fi
            ;;
        *.img.gz|*.gz)
            if command -v gzip >/dev/null 2>&1; then
                gzip -dc "$src" > "$dst"
            elif [ -n "$BB" ]; then
                "$BB" gzip -dc "$src" > "$dst"
            else
                die "missing gzip binary required to extract .img.gz"
            fi
            ;;
        *.zip)
            unzip_bin=$(find_tool unzip)
            [ -n "$unzip_bin" ] || die "missing unzip binary required to extract .zip"
            entry=$("$unzip_bin" -Z1 "$src" 2>/dev/null | grep -E '\.img$' | head -n 1 || true)
            [ -n "$entry" ] || die "zip archive contains no .img entry"
            "$unzip_bin" -p "$src" "$entry" > "$dst"
            ;;
        *.img|*.raw)
            cp -f "$src" "$dst"
            ;;
        *)
            die "unsupported input extension (expected .img.xz, .img.gz, .img, or .zip): $src"
            ;;
    esac
}

extract_apex_payloads() {
    mnt="$1"; gdir="$2"
    unzip_bin=$(find_tool unzip)
    [ -n "$unzip_bin" ] || { info "unzip unavailable; skipping optional A17 APEX payload extraction"; return 0; }
    apex_dir="$mnt/system/apex"
    [ -d "$apex_dir" ] || return 0
    extracted=0
    for m in os.statsd media media.swcodec resolv ipsec uwb devicelock scheduling neuralnetworks tzdata uprobestats npumanager webapp conscrypt profiling; do
        cand=""
        for p in "$apex_dir/com.android.${m}.apex" "$apex_dir/com.android.${m}.capex" \
                 "$apex_dir/com.google.android.${m}.apex" "$apex_dir/com.google.android.${m}.capex"; do
            [ -f "$p" ] && { cand="$p"; break; }
        done
        [ -n "$cand" ] || continue
        out_img="$gdir/${m}_payload.img"
        if "$unzip_bin" -p "$cand" apex_payload.img > "$out_img.tmp" 2>/dev/null && [ -s "$out_img.tmp" ]; then
            mv -f "$out_img.tmp" "$out_img"
            chmod 644 "$out_img" 2>/dev/null || true
            extracted=$((extracted + 1))
        else
            rm -f "$out_img.tmp"
        fi
    done
    info "Extracted $extracted APEX payload(s) from GSI /system/apex"
}

do_activate() {
    name=$(sanitize_name "$1")
    [ -n "$name" ] || die "invalid guest name"
    gdir="$STAGE/guests/$name"
    [ -d "$gdir" ] && [ ! -L "$gdir" ] || die "guest slot not found: $gdir"
    [ -f "$gdir/system.raw" ] && [ -f "$gdir/guest.json" ] || die "guest slot incomplete: $gdir"
    if [ -f "$STAGE/persist_session.active" ]; then
        die "an active session exists; return to One UI before activating a GSI slot"
    fi
    if awk -v p="$STAGE" '$5 == p || index($5, p "/") == 1 { f=1 } END { exit !f }' /proc/self/mountinfo 2>/dev/null; then
        die "stage has active mounts under $STAGE; return to One UI first"
    fi
    epoch=$(date +%s)
    if [ -f "$STAGE/system.raw" ] || [ -f "$STAGE/guest.json" ]; then
        backup="$STAGE/guests/.prev-$epoch"
        mkdir -p "$backup"
        for item in system.raw system.raw.id guest.json config.json; do
            [ -e "$STAGE/$item" ] && mv -f "$STAGE/$item" "$backup/$item"
        done
        info "Previous stage image files backed up to $backup"
    fi
    cp -f "$gdir/guest.json" "$STAGE/guest.json"
    [ -f "$gdir/config.json" ] && cp -f "$gdir/config.json" "$STAGE/config.json"
    ln -f "$gdir/system.raw" "$STAGE/system.raw" 2>/dev/null || cp -f "$gdir/system.raw" "$STAGE/system.raw"
    [ -f "$gdir/system.raw.id" ] && cp -f "$gdir/system.raw.id" "$STAGE/system.raw.id"
    mkdir -p "$STAGE/data"
    chmod 700 "$STAGE/data" 2>/dev/null || true
    for p in "$gdir"/*_payload.img; do
        [ -f "$p" ] && [ ! -L "$p" ] || continue
        bn=${p##*/}
        ln -f "$p" "$STAGE/$bn" 2>/dev/null || cp -f "$p" "$STAGE/$bn"
    done
    say "@@OK activate $name $STAGE"
    exit 0
}

while [ $# -gt 0 ]; do
    case "$1" in
        --file) SRC_FILE="${2:-}"; MODE="install"; shift 2 ;;
        --url) SRC_URL="${2:-}"; MODE="install"; shift 2 ;;
        --github-tag) GH_TAG="${2:-}"; MODE="install"; shift 2 ;;
        --repo) GH_REPO="${2:-}"; shift 2 ;;
        --variant) VARIANT="${2:-}"; shift 2 ;;
        --name|--slot) GUEST_NAME="${2:-}"; shift 2 ;;
        --stage) STAGE="${2:-}"; shift 2 ;;
        --no-mount) NO_MOUNT=1; shift ;;
        --skip-fsck) SKIP_FSCK=1; shift ;;
        --no-extract-apex) EXTRACT_APEX=0; shift ;;
        --extract-apex) EXTRACT_APEX=1; shift ;;
        --check-space-only) CHECK_SPACE_ONLY=1; shift ;;
        --inspect) MODE="inspect"; SRC_FILE="${2:-}"; shift 2 ;;
        --list) MODE="list"; shift ;;
        --export-summary) MODE="export"; OUT_FILE="${2:-}"; shift 2 ;;
        --activate) MODE="activate"; GUEST_NAME="${2:-}"; shift 2 ;;
        -h|--help)
            sed -n '2,20p' "$0"
            exit 0
            ;;
        *) die "unknown argument: $1" ;;
    esac
done

case "$MODE" in
    inspect) do_inspect "$SRC_FILE" ;;
    list) do_list ;;
    export) do_export_summary "$OUT_FILE" ;;
    activate) do_activate "$GUEST_NAME" ;;
    install) ;;
    *) die "specify --file, --github-tag, --url, --inspect, --list, --export-summary, or --activate" ;;
esac

# Validate stage and target slot (never touch block partitions).
[ -n "$STAGE" ] || die "empty --stage"
case "$STAGE" in
    /dev/*|/system*|/vendor*|/product*) die "refusing unsafe stage path: $STAGE" ;;
esac
mkdir -p "$STAGE/guests" "$STAGE/logs"

if [ -z "$GUEST_NAME" ]; then
    base="${SRC_FILE:-rising-${GH_TAG:-$DEFAULT_TAG}}"
    base=${base##*/}
    base=$(printf '%s' "$base" | sed 's/\.img\.xz$//i; s/\.img\.gz$//i; s/\.img$//i; s/\.zip$//i')
    GUEST_NAME=$(sanitize_name "$base")
fi
GUEST_NAME=$(sanitize_name "$GUEST_NAME")
[ -n "$GUEST_NAME" ] || die "invalid --name"
GUEST_DIR="$STAGE/guests/$GUEST_NAME"
[ ! -L "$GUEST_DIR" ] || die "guest directory is a symlink: $GUEST_DIR"

# Download if requested via GitHub Release or direct URL.
if [ -n "$GH_TAG" ]; then
    step "download 5"
    mkdir -p "$STAGE/incoming"
    download_release "$GH_REPO" "$GH_TAG" "$VARIANT" "$STAGE/incoming"
    TMP_DL="$SRC_FILE"
elif [ -n "$SRC_URL" ]; then
    step "download 5"
    mkdir -p "$STAGE/incoming"
    asset_name=${SRC_URL##*/}
    asset_name=$(printf '%s' "$asset_name" | sed 's/?.*$//')
    SRC_FILE="$STAGE/incoming/$asset_name"
    info "Downloading $asset_name"
    if command -v curl >/dev/null 2>&1; then
        curl -fL -C - --retry 3 -o "$SRC_FILE" "$SRC_URL" || die "download failed: $SRC_URL"
    elif command -v wget >/dev/null 2>&1; then
        wget -c -O "$SRC_FILE" "$SRC_URL" || die "download failed: $SRC_URL"
    else
        die "neither curl nor wget is available"
    fi
    TMP_DL="$SRC_FILE"
fi

[ -f "$SRC_FILE" ] && [ ! -L "$SRC_FILE" ] || die "source file not found: $SRC_FILE"
SRC_BYTES=$(file_bytes "$SRC_FILE")
SRC_NAME=${SRC_FILE##*/}

# Step 1: Free-space check (estimated unpacked size + 2 GiB margin).
step "space 8"
low_name=$(printf '%s' "$SRC_NAME" | tr 'A-Z' 'a-z')
case "$low_name" in
    *.img.xz|*.xz|*.zip) EST_BYTES=$((SRC_BYTES * 4)); [ "$EST_BYTES" -lt 6442450944 ] && EST_BYTES=6442450944 ;;
    *.img.gz|*.gz) EST_BYTES=$((SRC_BYTES * 3)); [ "$EST_BYTES" -lt 6442450944 ] && EST_BYTES=6442450944 ;;
    *) EST_BYTES=$SRC_BYTES ;;
esac
NEED_KB=$(( (EST_BYTES + 2147483648) / 1024 ))
AVAIL_KB=$(free_kb "$STAGE")
info "Space check: need ~${NEED_KB} KiB, available ${AVAIL_KB:-unknown} KiB"
if [ -n "$AVAIL_KB" ] && [ "$AVAIL_KB" -lt "$NEED_KB" ]; then
    die "insufficient space in $STAGE: need ${NEED_KB} KiB, have ${AVAIL_KB} KiB"
fi
[ "$CHECK_SPACE_ONLY" = 1 ] && { say "@@OK space $AVAIL_KB $NEED_KB"; exit 0; }

# Prepare clean guest slot (never wipe active guest data on re-install).
mkdir -p "$GUEST_DIR"
STAGING_IMG="$GUEST_DIR/staging.img"
STAGING_RAW="$GUEST_DIR/staging.raw"
rm -f "$STAGING_IMG" "$STAGING_RAW"

# Step 2: Streaming decompression.
step "decompress 15"
info "Extracting $SRC_NAME -> staging.img"
decompress_stream "$SRC_FILE" "$STAGING_IMG"
[ -s "$STAGING_IMG" ] || die "decompressed image is empty"

# Step 3: Android Sparse Image detection & conversion (0xED26FF3A).
step "format 40"
WORK_RAW="$STAGING_IMG"
WAS_SPARSE=0
if is_sparse "$STAGING_IMG"; then
    WAS_SPARSE=1
    SIMG=$(find_tool oneos_simg2img)
    [ -n "$SIMG" ] || SIMG=$(find_tool simg2img)
    [ -n "$SIMG" ] || die "image is Android Sparse (0xED26FF3A) but neither oneos_simg2img nor simg2img was found"
    info "Detected Android Sparse image; converting with $SIMG"
    "$SIMG" "$STAGING_IMG" "$STAGING_RAW" || die "sparse-to-raw conversion failed"
    rm -f "$STAGING_IMG"
    WORK_RAW="$STAGING_RAW"
fi

# Step 4: Filesystem detection (ext4 vs erofs).
FS_TYPE=$(detect_fs "$WORK_RAW" || true)
[ "$FS_TYPE" = ext4 ] || [ "$FS_TYPE" = erofs ] || {
    rm -f "$WORK_RAW"
    die "unsupported filesystem in image (expected ext4 0xEF53@0x438 or erofs 0xE0F5E1E2@0x400)"
}
info "Detected filesystem: $FS_TYPE (sparse_input=$WAS_SPARSE)"

TARGET_RAW="$GUEST_DIR/system.raw"
if [ "$FS_TYPE" = ext4 ]; then
    mv -f "$WORK_RAW" "$TARGET_RAW"
    if [ "$SKIP_FSCK" = 0 ] && command -v e2fsck >/dev/null 2>&1; then
        info "Checking ext4 consistency read-only (e2fsck -fn)"
        if e2fsck -fn "$TARGET_RAW" >/dev/null 2>&1; then
            :
        else
            rc=$?
            info "e2fsck -fn reported exit $rc (continuing without modifying image)"
        fi
    fi
elif [ "$FS_TYPE" = erofs ]; then
    if [ -r /proc/filesystems ] && grep -qw erofs /proc/filesystems; then
        info "Host kernel supports erofs; storing read-only erofs system.raw"
        mv -f "$WORK_RAW" "$TARGET_RAW"
    else
        EX_EROFS=$(find_tool extract.erofs)
        MK_EXT4=$(command -v mkfs.ext4 2>/dev/null || command -v mke2fs 2>/dev/null || true)
        [ -n "$EX_EROFS" ] && [ -n "$MK_EXT4" ] || {
            rm -f "$WORK_RAW"
            die "host kernel lacks erofs support and extract.erofs/mkfs.ext4 are unavailable"
        }
        info "Host kernel lacks erofs; repacking to ext4 using $EX_EROFS"
        TMP_UNPACK="$GUEST_DIR/.erofs_unpack"
        rm -rf "$TMP_UNPACK" && mkdir -p "$TMP_UNPACK"
        "$EX_EROFS" -i "$WORK_RAW" -o "$TMP_UNPACK" -x || die "extract.erofs failed"
        UNPACK_DIR="$TMP_UNPACK/system"
        [ -d "$UNPACK_DIR" ] || UNPACK_DIR="$TMP_UNPACK"
        UNPACK_KB=$(du -sk "$UNPACK_DIR" | awk '{print $1}')
        IMG_MB=$(( (UNPACK_KB + 524288) / 1024 ))
        "$MK_EXT4" -t ext4 -d "$UNPACK_DIR" -m 0 "$TARGET_RAW" "${IMG_MB}M" || die "mkfs.ext4 repack failed"
        rm -rf "$TMP_UNPACK" "$WORK_RAW"
        FS_TYPE="ext4"
    fi
fi
chmod 0644 "$TARGET_RAW"

# Step 5: Inspect SAR layout via temporary read-only loop mount (when root & enabled).
step "sar 65"
IS_SAR=false
REL_VER="unknown"
SDK_VER="unknown"
PROD_NAME="unknown"
HAS_SYSTEM_EXT=false
HAS_PRODUCT=false
HAS_RW_SYSTEM=false
HAS_PHH_INIT=false
ROM_FAMILY="treble_gsi"
case "$low_name" in
    *rising*) ROM_FAMILY="rising_revived" ;;
esac

ensure_loop_nodes() {
    _i=50
    while [ "$_i" -le 150 ]; do
        _m=$((_i * 8))
        [ -b "/dev/block/loop$_i" ] || mknod "/dev/block/loop$_i" b 7 "$_m" 2>/dev/null || true
        [ -b "/dev/loop$_i" ] || mknod "/dev/loop$_i" b 7 "$_m" 2>/dev/null || true
        _i=$((_i + 1))
    done
}

attach_loop_ro() {
    _img="$1"
    TMP_LOOP=""
    _cand=""
    if [ -n "$BB" ]; then
        _cand=$("$BB" losetup -f 2>/dev/null || true)
    fi
    if [ -z "$_cand" ] && command -v losetup >/dev/null 2>&1; then
        _cand=$(losetup -f 2>/dev/null || true)
    fi
    if [ -z "$_cand" ] || [ ! -b "$_cand" ]; then
        ensure_loop_nodes
        if [ -n "$BB" ]; then
            _cand=$("$BB" losetup -f 2>/dev/null || true)
        fi
        if [ -z "$_cand" ] && command -v losetup >/dev/null 2>&1; then
            _cand=$(losetup -f 2>/dev/null || true)
        fi
    fi
    if [ -n "$_cand" ]; then
        _alt=""
        case "$_cand" in
            /dev/loop*) _alt="/dev/block/${_cand#/dev/}" ;;
            /dev/block/loop*) _alt="/dev/${_cand#/dev/block/}" ;;
        esac
        if [ -n "$_alt" ] && [ -b "$_alt" ] && [ ! -b "$_cand" ]; then
            _cand="$_alt"
        fi
        if [ -n "$BB" ] && "$BB" losetup -r "$_cand" "$_img" 2>/dev/null; then
            TMP_LOOP="$_cand"
            return 0
        fi
        if [ -x /system/bin/losetup ] && /system/bin/losetup -r "$_cand" "$_img" 2>/dev/null; then
            TMP_LOOP="$_cand"
            return 0
        fi
        if command -v losetup >/dev/null 2>&1 && losetup -r "$_cand" "$_img" 2>/dev/null; then
            TMP_LOOP="$_cand"
            return 0
        fi
    fi
    if [ -n "$BB" ]; then
        _shown=$("$BB" losetup -r -f --show "$_img" 2>/dev/null || true)
        if [ -n "$_shown" ]; then
            TMP_LOOP="$_shown"
            return 0
        fi
    fi
    if [ -x /system/bin/losetup ]; then
        _shown=$(/system/bin/losetup -r -f --show "$_img" 2>/dev/null || true)
        if [ -n "$_shown" ]; then
            TMP_LOOP="$_shown"
            return 0
        fi
    fi
    return 1
}

detach_loop() {
    [ -n "$TMP_LOOP" ] || return 0
    if [ -n "$BB" ]; then
        "$BB" losetup -d "$TMP_LOOP" 2>/dev/null || true
    fi
    if command -v losetup >/dev/null 2>&1; then
        losetup -d "$TMP_LOOP" 2>/dev/null || true
    fi
    TMP_LOOP=""
}

MOUNT_ERR=""
try_mount_once() {
    _tm_kind="$1"; _tm_opts="$2"; _tm_src="$3"; _tm_dst="$4"
    if [ "$_tm_kind" = bb ]; then
        [ -n "$BB" ] || return 1
        if _tm_out=$("$BB" mount -t "$FS_TYPE" -o "$_tm_opts" "$_tm_src" "$_tm_dst" 2>&1); then
            return 0
        else
            _tm_rc=$?
            _tm_lbl="bb-mount"
        fi
    else
        _tm_bin="/system/bin/mount"
        [ -x "$_tm_bin" ] || _tm_bin="mount"
        if _tm_out=$("$_tm_bin" -t "$FS_TYPE" -o "$_tm_opts" "$_tm_src" "$_tm_dst" 2>&1); then
            return 0
        else
            _tm_rc=$?
            _tm_lbl="sys-mount"
        fi
    fi
    _tm_out=$(printf '%s' "$_tm_out" | tr '\r\n' ' ' | cut -c1-140)
    MOUNT_ERR="${MOUNT_ERR:+$MOUNT_ERR | }$_tm_lbl(-o $_tm_opts rc=$_tm_rc: ${_tm_out:-err})"
    return 1
}

inspect_with_debugfs() {
    _dbg=$(find_tool debugfs)
    [ -n "$_dbg" ] || [ ! -x /usr/sbin/debugfs ] || _dbg="/usr/sbin/debugfs"
    [ -n "$_dbg" ] || return 1
    _bp_tmp="$GUEST_DIR/.build.prop.tmp"
    rm -f "$_bp_tmp"
    "$_dbg" -R "dump /system/build.prop $_bp_tmp" "$TARGET_RAW" >/dev/null 2>&1 || true
    if [ ! -s "$_bp_tmp" ]; then
        rm -f "$_bp_tmp"
        return 1
    fi
    IS_SAR=true
    REL_VER=$(prop_get "$_bp_tmp" "ro.build.version.release")
    SDK_VER=$(prop_get "$_bp_tmp" "ro.build.version.sdk")
    PROD_NAME=$(prop_get "$_bp_tmp" "ro.product.system.name")
    [ -n "$REL_VER" ] || REL_VER="unknown"
    [ -n "$SDK_VER" ] || SDK_VER="unknown"
    [ -n "$PROD_NAME" ] || PROD_NAME="unknown"
    if grep -q '^ro\.rising\.' "$_bp_tmp" 2>/dev/null; then
        ROM_FAMILY="rising_revived"
    fi
    rm -f "$_bp_tmp"
    if "$_dbg" -R "stat /system/system_ext" "$TARGET_RAW" 2>/dev/null | grep -q 'Type: directory'; then
        HAS_SYSTEM_EXT=true
    fi
    if "$_dbg" -R "stat /system/product" "$TARGET_RAW" 2>/dev/null | grep -q 'Type: directory'; then
        HAS_PRODUCT=true
    fi
    if "$_dbg" -R "stat /system/bin/rw-system.sh" "$TARGET_RAW" 2>/dev/null | grep -q 'Type: regular'; then
        HAS_RW_SYSTEM=true
    fi
    if "$_dbg" -R "ls /system/etc/init" "$TARGET_RAW" 2>/dev/null | grep -qiE 'phh|treble'; then
        HAS_PHH_INIT=true
    fi
    return 0
}

if [ "$NO_MOUNT" = 0 ] && [ "$(id -u)" = 0 ]; then
    MOUNTED_OK=0
    TMP_MNT="$GUEST_DIR/.sar_mnt"
    rm -rf "$TMP_MNT" && mkdir -p "$TMP_MNT"
    attach_loop_ro "$TARGET_RAW" || die "losetup -r failed on $TARGET_RAW (bb=${BB:-none})"
    if [ "$FS_TYPE" = ext4 ]; then
        if try_mount_once bb "ro,noload" "$TMP_LOOP" "$TMP_MNT" ||
           try_mount_once bb "ro" "$TMP_LOOP" "$TMP_MNT" ||
           try_mount_once sys "ro,noload" "$TMP_LOOP" "$TMP_MNT" ||
           try_mount_once sys "ro" "$TMP_LOOP" "$TMP_MNT"; then
            MOUNTED_OK=1
        fi
    else
        if try_mount_once bb "ro" "$TMP_LOOP" "$TMP_MNT" ||
           try_mount_once sys "ro" "$TMP_LOOP" "$TMP_MNT"; then
            MOUNTED_OK=1
        fi
    fi

    if [ "$MOUNTED_OK" = 0 ]; then
        _alt_mnt="/dev/.oneos_sar_mnt_$$"
        if rm -rf "$_alt_mnt" 2>/dev/null && mkdir -p "$_alt_mnt" 2>/dev/null; then
            if [ "$FS_TYPE" = ext4 ]; then
                if try_mount_once bb "ro,noload" "$TMP_LOOP" "$_alt_mnt" ||
                   try_mount_once sys "ro,noload" "$TMP_LOOP" "$_alt_mnt"; then
                    rmdir "$TMP_MNT" 2>/dev/null || true
                    TMP_MNT="$_alt_mnt"
                    MOUNTED_OK=1
                fi
            else
                if try_mount_once bb "ro" "$TMP_LOOP" "$_alt_mnt" ||
                   try_mount_once sys "ro" "$TMP_LOOP" "$_alt_mnt"; then
                    rmdir "$TMP_MNT" 2>/dev/null || true
                    TMP_MNT="$_alt_mnt"
                    MOUNTED_OK=1
                fi
            fi
            if [ "$MOUNTED_OK" = 0 ]; then
                rmdir "$_alt_mnt" 2>/dev/null || true
            fi
        fi
    fi

    if [ "$MOUNTED_OK" = 0 ] && [ "$FS_TYPE" = ext4 ]; then
        detach_loop
        if try_mount_once bb "loop,ro,noload" "$TARGET_RAW" "$TMP_MNT" ||
           try_mount_once sys "loop,ro,noload" "$TARGET_RAW" "$TMP_MNT" ||
           try_mount_once sys "loop,ro" "$TARGET_RAW" "$TMP_MNT"; then
            MOUNTED_OK=1
        fi
    fi

    if [ "$MOUNTED_OK" = 1 ]; then
        BP="$TMP_MNT/system/build.prop"
        [ -f "$BP" ] || die "not a valid SAR TrebleDroid GSI: system/build.prop missing"
        IS_SAR=true
        REL_VER=$(prop_get "$BP" "ro.build.version.release")
        SDK_VER=$(prop_get "$BP" "ro.build.version.sdk")
        PROD_NAME=$(prop_get "$BP" "ro.product.system.name")
        [ -n "$REL_VER" ] || REL_VER="unknown"
        [ -n "$SDK_VER" ] || SDK_VER="unknown"
        [ -n "$PROD_NAME" ] || PROD_NAME="unknown"
        if grep -q '^ro\.rising\.' "$BP" 2>/dev/null; then
            ROM_FAMILY="rising_revived"
        fi
        [ -d "$TMP_MNT/system/system_ext" ] && [ ! -L "$TMP_MNT/system/system_ext" ] && HAS_SYSTEM_EXT=true
        [ -d "$TMP_MNT/system/product" ] && [ ! -L "$TMP_MNT/system/product" ] && HAS_PRODUCT=true
        [ -f "$TMP_MNT/system/bin/rw-system.sh" ] && HAS_RW_SYSTEM=true
        for rc in "$TMP_MNT"/system/etc/init/*phh*.rc "$TMP_MNT"/system/etc/init/*treble*.rc; do
            [ -f "$rc" ] && { HAS_PHH_INIT=true; break; }
        done
        HOST_SDK=$(getprop ro.build.version.sdk 2>/dev/null || echo "")
        if [ "$EXTRACT_APEX" = 1 ] && [ "$HOST_SDK" = "36" ] && [ "$SDK_VER" = "37" ]; then
            extract_apex_payloads "$TMP_MNT" "$GUEST_DIR"
        fi
        info "SAR verified: release=$REL_VER sdk=$SDK_VER product=$PROD_NAME family=$ROM_FAMILY system_ext=$HAS_SYSTEM_EXT product_dir=$HAS_PRODUCT"
        if [ -n "$BB" ]; then "$BB" umount -l "$TMP_MNT" 2>/dev/null || umount -l "$TMP_MNT" 2>/dev/null || true; else umount -l "$TMP_MNT" 2>/dev/null || true; fi
        rmdir "$TMP_MNT" 2>/dev/null || true
        TMP_MNT=""
        detach_loop
    elif [ "$FS_TYPE" = ext4 ] && inspect_with_debugfs; then
        rmdir "$TMP_MNT" 2>/dev/null || true
        TMP_MNT=""
        detach_loop
        info "SAR verified via debugfs (loop mount failed: $MOUNT_ERR): release=$REL_VER sdk=$SDK_VER product=$PROD_NAME family=$ROM_FAMILY"
    else
        _kmsg=""
        if command -v dmesg >/dev/null 2>&1; then
            _kmsg=$(dmesg 2>/dev/null | grep -iE 'EXT4-fs|erofs|loop[0-9]|avc:.*mount' | tail -n 3 | tr '\r\n' ' ' | cut -c1-180 || true)
        fi
        _loop_dbg="${TMP_LOOP:-none}"
        detach_loop
        rmdir "$TMP_MNT" 2>/dev/null || true
        TMP_MNT=""
        die "failed to mount $FS_TYPE image read-only (loop=$_loop_dbg bb=${BB:-none} errs=$MOUNT_ERR${_kmsg:+ dmesg=$_kmsg})"
    fi
else
    info "Skipping temporary loop mount (--no-mount or non-root)"
    IS_SAR=true
fi

# Reclaim zero-filled blocks after mount verification (preserves logical size and SHA-256).
if command -v fallocate >/dev/null 2>&1; then
    _sz_before=$(file_bytes "$TARGET_RAW")
    if fallocate -d "$TARGET_RAW" 2>/dev/null; then
        _sz_after=$(file_bytes "$TARGET_RAW")
        [ "$_sz_after" = "$_sz_before" ] || info "WARNING: fallocate -d changed logical size ($_sz_before -> $_sz_after)"
    fi
fi

# Step 6: Initialize clean isolated userdata & register guest metadata.
step "register 90"
mkdir -p "$GUEST_DIR/data"
chmod 0700 "$GUEST_DIR/data" 2>/dev/null || true

RAW_BYTES=$(file_bytes "$TARGET_RAW")
if command -v sha256sum >/dev/null 2>&1; then
    RAW_SHA=$(sha256sum "$TARGET_RAW" | awk '{print $1}')
elif [ -n "$BB" ]; then
    RAW_SHA=$("$BB" sha256sum "$TARGET_RAW" | awk '{print $1}')
else
    RAW_SHA=""
fi
NOW_EPOCH=$(date +%s)
HOST_SDK=$(getprop ro.build.version.sdk 2>/dev/null || echo "")
A17_NEEDED=false
if [ "$HOST_SDK" = "36" ] && [ "$SDK_VER" = "37" ]; then
    A17_NEEDED=true
fi

if [ -n "$RAW_SHA" ] && stat -c '%d:%i:%s:%Y' "$TARGET_RAW" >/dev/null 2>&1; then
    ID_STAT=$(stat -c '%d:%i:%s:%Y' "$TARGET_RAW")
    printf '%s %s %s\n' "$RAW_BYTES" "$RAW_SHA" "$ID_STAT" > "$GUEST_DIR/system.raw.id"
    chmod 0644 "$GUEST_DIR/system.raw.id"
fi

cat > "$GUEST_DIR/guest.json" <<EOF
{
  "schema": 1,
  "id": "$(json_esc "$GUEST_NAME")",
  "profile": "gsi_treble",
  "rom_family": "$(json_esc "$ROM_FAMILY")",
  "fs_type": "$(json_esc "$FS_TYPE")",
  "is_sar": $IS_SAR,
  "release_version": "$(json_esc "$REL_VER")",
  "sdk_version": "$(json_esc "$SDK_VER")",
  "product_name": "$(json_esc "$PROD_NAME")",
  "has_system_ext": $HAS_SYSTEM_EXT,
  "has_product": $HAS_PRODUCT,
  "has_rw_system": $HAS_RW_SYSTEM,
  "has_phh_init": $HAS_PHH_INIT,
  "a17_on_a16_needed": $A17_NEEDED,
  "source_name": "$(json_esc "$SRC_NAME")",
  "source_bytes": $SRC_BYTES,
  "sparse_input": $([ "$WAS_SPARSE" = 1 ] && echo true || echo false),
  "raw_bytes": $RAW_BYTES,
  "raw_sha256": "$(json_esc "$RAW_SHA")",
  "created_at": $NOW_EPOCH
}
EOF
chmod 0644 "$GUEST_DIR/guest.json"

cat > "$GUEST_DIR/config.json" <<EOF
{
  "schema": 1,
  "guest_id": "$(json_esc "$GUEST_NAME")",
  "display_name": "$(json_esc "$GUEST_NAME")",
  "profile": "gsi_treble",
  "rom_family": "$(json_esc "$ROM_FAMILY")",
  "fs_type": "$(json_esc "$FS_TYPE")",
  "is_sar": $IS_SAR,
  "isolation": {
    "bt_disabled": true,
    "hide_gms": false,
    "oneos_shared": true
  }
}
EOF
chmod 0644 "$GUEST_DIR/config.json"

step "done 100"
say "@@OK gsi_install $GUEST_NAME $FS_TYPE $RAW_BYTES $GUEST_DIR"
info "Next step: activate with 'sh $0 --activate $GUEST_NAME --stage $STAGE', then boot with a matching gsi_treble overlay set or ONEOS_GSI_ALLOW_UNGUARDED=1 (MVP test)."
