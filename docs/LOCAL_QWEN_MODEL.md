# Local Qwen model (optional)

This repository already contains a Qwen integration in `qwen_client.py`, `qwen_analyst.py`, and `engine.py`. Do not build a second integration. The analyst reads cached headlines and a small market-context summary, then stores a validated advisory result. It runs in the background; the scanner only reads the cached result.

Qwen is optional and OFF by default. Keep `QWEN_MODE=advisory` while evaluating it. The model cannot create entries, place orders, change position sizes, close positions, or modify risk limits.

## Existing Termux installation

The tested local model is already installed outside this repository:

- Model: `~/AI-MODELS/QWEN/models/Qwen3.5-2B-Q4_K_M.gguf`
- Approximate size: 1.3 GB
- llama.cpp build: `~/AI-MODELS/QWEN/llama.cpp/`
- Expected server binary: `~/AI-MODELS/QWEN/llama.cpp/build/bin/llama-server`

**Do not download another copy** when this file is present. The download script below is only a fallback for a different device or a fresh installation.

## Start llama-server in Termux

In a dedicated Termux session, run:

```bash
~/AI-MODELS/QWEN/llama.cpp/build/bin/llama-server \
  -m ~/AI-MODELS/QWEN/models/Qwen3.5-2B-Q4_K_M.gguf \
  --host 127.0.0.1 --port 8081 -c 2048 -t 4
```

Keep this session running. In another Termux session, verify the local API:

```bash
curl -fsS http://127.0.0.1:8081/health
```

A successful response confirms the server is reachable. If the binary path differs, locate it with:

```bash
find ~/AI-MODELS/QWEN ~/llama.cpp -type f -name llama-server 2>/dev/null
```

## Enable the existing project integration

In a separate Termux session, from the project root:

```bash
cd ~/AI-QUANT-X-ANDROID
QWEN_ENABLED=true QWEN_MODE=advisory \
QWEN_BASE_URL=http://127.0.0.1:8081 \
python main.py
```

Alternatively, put these variables in the project's local `.env` file (do not commit `.env`). The app's own dashboard uses its configured `PORT`; Qwen must remain on a different port, such as 8081.

The engine starts the Qwen analyst in a background task. It waits briefly after startup, then analyzes cached headlines and a small context summary. If no headlines are available, it skips the model call. The dashboard/status exposes the analyst state when enabled. If Qwen is unavailable or returns invalid output, the main analysis continues without it.

## Existing integration tests

Run the repository's Qwen tests from the project environment:

```bash
python -m unittest tests.test_qwen_integration -v
```

Also run the full project test suite before considering any integration change complete.

## Optional download for a fresh device only

The model binary is not committed to GitHub because it is large. If the model is not already installed, the pinned downloader can place a copy under the repository's `models/` directory:

```bash
bash scripts/download_qwen_model.sh
```

The script checks available space and verifies the pinned SHA-256. It is not needed on the Termux installation described above.

## Limitations

- Qwen is a language-model analyst, not a validated predictive model. Its output is not evidence of predictive edge or improved research results.
- It does not become part of ChatGPT and does not give ChatGPT direct access to the repository or the phone.
- The current integration analyzes cached headlines and limited context; it is not an autonomous code-review agent.
- Keep it advisory-only while validating latency, output quality, failure handling, and test results.
