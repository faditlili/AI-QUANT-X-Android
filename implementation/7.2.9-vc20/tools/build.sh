#!/bin/sh
# APKTOOL=apktool_3.0.3.jar SIGNER=uber-apk-signer-1.3.0.jar KS=aiqx.jks KS_PASS=... sh tools/build.sh
# Optional: AAPT2=/path/to/aapt2 (required on ARM64/Termux), OUT=/output/dir
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=$(realpath -m "${OUT:-$ROOT/../aiqx-out}")
CERT=803c9d2fb5c7cb8d4bbd035a114062a229db527bf03af77950f07fe4bdec7e36
die() { echo "ERROR: $*" >&2; exit 1; }
for c in java python3 sha1sum realpath; do command -v "$c" >/dev/null || die "missing command: $c"; done
for v in APKTOOL SIGNER KS; do eval p=\${$v:-}; [ -f "$p" ] || die "$v is not set to an existing file"; done
[ -n "${KS_PASS:-}" ] || die "KS_PASS is not set"
[ "$(uname -m)" != aarch64 ] || [ -x "${AAPT2:-}" ] || die "on ARM64 set AAPT2 to an ARM64 aapt2 binary"
C="$ROOT/apktool-resources/assets/chaquopy"
grep -q "\"app.imy\":\"$(sha1sum "$C/app.imy" | cut -d' ' -f1)\"" "$C/build.json" || die "app.imy SHA-1 differs from build.json"
APKTOOL=$(realpath "$APKTOOL"); SIGNER=$(realpath "$SIGNER"); KS=$(realpath "$KS")
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
cp -r "$ROOT/apktool-resources" "$W/p"; rm -rf "$W/p/build"; cd "$W"
java -jar "$APKTOOL" b p -o unsigned.apk ${AAPT2:+--aapt "$AAPT2"}
python3 "$ROOT/tools/patch_manifest.py"
java -jar "$SIGNER" -a patched.apk --ks "$KS" --ksAlias aiqx --ksPass "$KS_PASS" --ksKeyPass "$KS_PASS" -o out --verbose > sign.log || { cat sign.log >&2; die "signing failed"; }
grep -q "SHA256: $CERT" sign.log || die "signing certificate is not the expected one"
mkdir -p "$OUT"; cp out/*.apk "$OUT/AI-QUANT-X-7.2.9-vc20.apk"
sha256sum "$OUT/AI-QUANT-X-7.2.9-vc20.apk"
