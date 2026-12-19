# Android port — test baseline

## Executed tests

| Test | Result | Notes |
|---|---:|---|
| Original Python unit suite | 516 passed, 3 skipped | Python 3.14.10 Termux virtual environment; 254.923 seconds |
| Android Python bridge lifecycle | 1 passed | Start, snapshot, pause, resume, stop, restart, SQLite persistence; fake network adapters |
| Existing Qwen integration suite | 52 passed | Ran from the separate CodeOnTheGo Qwen integration copy; this is not a native Android inference test |
| Python source syntax compile | Passed | 74 Python files in app/src/main/python |
| Earlier Android module unit tests | 12 passed | 8 Model Manager + 4 Backup tests on the earlier source state; must be rerun after the latest Android changes |

## Not yet verified

- Chaquopy Android wheel resolution on the final Linux build host.
- Full native CMake/NDK build for arm64-v8a.
- Final APK assembly.
- Native Qwen generation inside the APK.
- Native Llama generation inside the APK.
- Android installation and runtime testing on Android 16.
- Backup/restore integration with both databases and GGUF model files on an Android device.
- Network transitions and process/background behaviour on the target device.

A build or test is not considered complete until it is executed in the final Colab build and the resulting APK is installed and exercised on Android.
