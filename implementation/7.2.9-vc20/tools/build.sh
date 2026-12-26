#!/bin/sh
# Build the complete archive source tree without modifying it.
# SOURCE_ROOT=/path/to/extracted/source-7.2.9 APKTOOL=... SIGNER=... KS=... KS_PASS=... sh implementation/7.2.9-vc20/tools/build.sh
set -eu
OVERLAY=$(cd "$(dirname "$0")/.." && pwd)
: "${SOURCE_ROOT:?Set SOURCE_ROOT to the extracted source-7.2.9 directory}"
[ -d "$SOURCE_ROOT/apktool-resources" ] || { echo "ERROR: SOURCE_ROOT lacks apktool-resources" >&2; exit 1; }
[ -f "$SOURCE_ROOT/tools/build.sh" ] || { echo "ERROR: SOURCE_ROOT lacks original tools/build.sh" >&2; exit 1; }
for v in APKTOOL SIGNER KS; do
    eval p=\${$v:-}
    [ -f "$p" ] || { echo "ERROR: $v is not set to an existing file" >&2; exit 1; }
    eval export "$v=$(realpath "$p")"
done
[ -n "${KS_PASS:-}" ] || { echo "ERROR: KS_PASS is not set" >&2; exit 1; }
if [ -n "${AAPT2:-}" ]; then export AAPT2="$(realpath "$AAPT2")"; fi
OUT=$(realpath -m "${OUT:-$OVERLAY/../../aiqx-out}")
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
cp -a "$SOURCE_ROOT/." "$W/source/"
cp "$OVERLAY/AndroidManifest.xml" "$W/source/apktool-resources/AndroidManifest.xml"
cp "$OVERLAY/tools/patch_manifest.py" "$W/source/tools/patch_manifest.py"
cd "$W/source"
OUT="$OUT" sh tools/build.sh
