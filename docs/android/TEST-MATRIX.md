# Verification matrix

| Area | Test | Status |
|---|---|---|
| Build | Gradle sync / assembleDebug | Not run |
| App | install, launch, screen navigation | Not run |
| Room | create/read/delete conversations | Not run |
| DataStore | persist context setting | Not run |
| Network | Wi-Fi/mobile transitions | Not run |
| Model files | SHA-256 known-vector unit test | Source added; not run |
| Native | C++ JNI syntax check against API-shaped stubs | Passed (syntax only; not a substitute for NDK build) |
| Native | Pinned-header API review (llama.cpp v1.2.0) | Reviewed; deprecated batch helper remains declared |
| Native | Prompt chunking bounded by runtime n_batch | Source invariant passed; runtime execution not tested |
| Native | Pinned llama.cpp v1.2.0 API reviewed against upstream header | Reviewed |
| Native | Android NDK/CMake build and JNI load | Not run |
| Qwen | load + Arabic generation on device | Not run |
| Llama | load + generation on device | Not run |
| Backup | export/restore with DB consistency | Not run; export helper only |
| Lifecycle | process death, low RAM, thermal | Not run |
