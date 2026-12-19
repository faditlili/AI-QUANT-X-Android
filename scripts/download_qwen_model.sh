#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODEL_DIR="$ROOT/app/src/main/assets/models"
MODEL_NAME="Qwen3.5-2B-Q4_K_M.gguf"
MODEL_PATH="$MODEL_DIR/$MODEL_NAME"
PART_PATH="$MODEL_PATH.part"
REPO="unsloth/Qwen3.5-2B-GGUF"
REVISION="e16cafb2dd14c4371d49ba6447e0e9cb558b4bc9"
URL="https://huggingface.co/$REPO/resolve/$REVISION/$MODEL_NAME?download=true"
EXPECTED_SIZE=1280835840
EXPECTED_SHA256="aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"

fail() { echo "ERROR: $*" >&2; exit 1; }
command -v curl >/dev/null 2>&1 || fail "curl is required"
command -v sha256sum >/dev/null 2>&1 || fail "sha256sum is required"
command -v stat >/dev/null 2>&1 || fail "stat is required"
mkdir -p "$MODEL_DIR"

verify_model() {
  local path="$1"
  local size digest
  size="$(stat -c %s "$path")" || return 1
  if [[ "$size" != "$EXPECTED_SIZE" ]]; then
    echo "ERROR: size mismatch for $path (expected $EXPECTED_SIZE, got $size)" >&2
    return 1
  fi
  digest="$(sha256sum "$path" | awk '{print $1}')" || return 1
  if [[ "$digest" != "$EXPECTED_SHA256" ]]; then
    echo "ERROR: SHA-256 mismatch for $path ($digest)" >&2
    return 1
  fi
}

if [[ -f "$MODEL_PATH" ]]; then
  verify_model "$MODEL_PATH" || fail "existing model was left untouched; replace it only with the verified artifact"
  echo "Qwen model already present and verified: $MODEL_PATH"
  exit 0
fi

FREE_KB="$(df -Pk "$ROOT" | awk 'NR==2 {print $4}')"
[[ -n "$FREE_KB" && "$FREE_KB" -ge 4000000 ]] || fail "at least 4 GB free space is required for the model and APK build"

echo "Downloading the pinned Qwen3.5-2B Q4_K_M artifact from $REPO@$REVISION"
curl --fail --location --retry 5 --retry-all-errors --continue-at - \
  --output "$PART_PATH" "$URL"

if ! verify_model "$PART_PATH"; then
  rm -f "$PART_PATH"
  fail "downloaded model did not pass size/SHA-256 verification"
fi
mv "$PART_PATH" "$MODEL_PATH"
echo "SUCCESS: Qwen model downloaded and SHA-256 verified."
