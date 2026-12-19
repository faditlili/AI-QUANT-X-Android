# Batch 12 — live device resource dashboard

## Changes
- Resource screen refreshes RAM, data-partition free storage, and battery percentage every five seconds while the screen is visible.
- Polling runs on `Dispatchers.IO` and is cancelled automatically when navigating away.
- Added low-memory and storage-pressure indicators. RAM pressure is reported when Android sets `MemoryInfo.lowMemory` or available RAM falls below a conservative 12% heuristic; storage pressure is below 1 GiB.
- Device resource reader now handles unavailable ActivityManager/BatteryManager services explicitly/safely.

## Limits
- This is a foreground-only snapshot monitor, not a persistent service.
- CPU utilization and thermal sensors are not measured in this batch.
- Thresholds are advisory and do not guarantee Android will keep the process alive.
- No network transmission or model loading is performed.

## Verification
- Static source review completed.
- Full Gradle/Compose build and physical-device validation still require Android SDK/NDK and Gradle wrapper runtime.
