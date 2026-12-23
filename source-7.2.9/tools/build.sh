#!/bin/sh
# Usage: APKTOOL=apktool.jar SIGNER=uber-apk-signer.jar KS=aiqx.jks KS_PASS=... sh tools/build.sh
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd); W=$(mktemp -d)
APKTOOL=$(realpath "$APKTOOL"); SIGNER=$(realpath "$SIGNER"); KS=$(realpath "$KS")
cp -r "$ROOT/apktool-resources" "$W/p"; cd "$W"
java -jar "$APKTOOL" b p -o unsigned.apk ${AAPT2:+--aapt "$AAPT2"}
python3 "$ROOT/tools/patch_manifest.py"
java -jar "$SIGNER" -a patched.apk --ks "$KS" --ksAlias aiqx --ksPass "$KS_PASS" --ksKeyPass "$KS_PASS" -o out
cp out/*.apk "$ROOT/AIQX-built.apk"
