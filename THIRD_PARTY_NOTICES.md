# Third-party notices

## llama.cpp native inference engine

- Upstream project: `ggml-org/llama.cpp`.
- Pinned source revision: `7b923e60af99239b876f33c192b736623ab573cf`.
- Immutable source archive SHA-256: `f9de435f3b356d0be32198a3db551c100dcf2f6a4c85afb9c0f69a986a422fc0`.
- License: MIT.
- License text: `docs/android/licenses/llama.cpp/LICENSE-MIT.txt`.
- The project name refers to the native inference engine only; it is not a second model.

## Qwen3.5-2B Q4_K_M model

- Upstream GGUF repository: `unsloth/Qwen3.5-2B-GGUF`.
- Pinned file revision: `e16cafb2dd14c4371d49ba6447e0e9cb558b4bc9`.
- Artifact: `Qwen3.5-2B-Q4_K_M.gguf`.
- Exact size: `1,280,835,840` bytes.
- SHA-256: `aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223`.
- License: Apache-2.0, inherited from the Qwen3.5-2B model.
- Retained notices: `docs/android/licenses/qwen/LICENSE-APACHE-2.0.txt` and `docs/android/licenses/qwen/UNSLOTH-GGUF-README.md`.

The Android application supports and packages this single Qwen model. No Llama-family or Granite model weights are included. The build helper downloads this immutable file revision and refuses to package it unless both its exact size and SHA-256 match the values above.


## Embedded Python runtime dependencies

The following direct Python dependencies are bundled for the Android ARM64 / Python 3.13 runtime. Their upstream license texts are retained under docs/android/licenses/python/.

| Package | Android runtime version | License |
|---|---:|---|
| NumPy | 2.3.2 | BSD-3-Clause |
| pandas | 2.3.2 | BSD-3-Clause |
| SciPy | 1.16.1 | BSD-3-Clause (with third-party component notices in its license file) |
| scikit-learn | 1.7.1 | BSD-3-Clause |
| joblib | 1.6.0 | BSD-3-Clause |
| threadpoolctl | 3.8.0 | BSD-3-Clause |
| aiohttp | 3.14.5 | Apache-2.0 |
| websockets | 17.4 | BSD-3-Clause |
| python-dotenv | 1.2.4 | BSD-3-Clause |

The dependency resolver also includes transitive packages required by these projects. Their package metadata and license files are retained in the Chaquopy build dependency set; the direct package notices above do not replace those upstream notices.
