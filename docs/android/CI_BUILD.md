# Android CI and reproducible Qwen APK

The Android workflow is intentionally self-contained. It runs on pushes to the development branches, pull requests targeting `main`, and manual dispatches. It does not need repository secrets or a remote inference service.

## Build contract

- Java 21 and Gradle Wrapper 9.1.0.
- Android SDK Platform 36 and Build Tools 36.0.0.
- NDK 31.0.16996043 and CMake 3.22.1.
- Python 3.13 for the embedded Python build and source tests, including the ARM64 scikit-learn runtime.
- ARM64-only native inference runtime, fetched from an immutable llama.cpp source archive with a pinned SHA-256 (no full Git-history clone).
- One bundled model: Qwen3.5-2B Q4_K_M.

The model is not stored as a Git blob. `scripts/download_qwen_model.sh` downloads the immutable Hugging Face file revision and verifies its exact 1,280,835,840-byte size and SHA-256 before the APK build. A bad or partial file is never packaged.

## Validation gates

1. Compile all embedded Python modules.
2. Run the Android-specific Python unit tests.
3. Run Kotlin/Gradle unit tests.
4. Assemble the debug APK.
5. Verify application ID, bundled Qwen asset, ARM64 native library, 16 KB ZIP alignment, and APK signature.
6. Publish the APK and a release-verification text report as a GitHub Actions artifact.

A successful CI build proves that the APK was assembled and passed static package checks. It does **not** prove native inference on a physical device; that remains a separate device-level check. The user's already-working local application is not replaced by CI output.

## Run locally from Ubuntu

```bash
bash scripts/download_qwen_model.sh
./gradlew --no-daemon --no-configuration-cache --max-workers=2 testDebugUnitTest assembleDebug
```

The downloaded model remains ignored by Git. Do not commit the 1.28 GB GGUF or an APK to the source repository.
