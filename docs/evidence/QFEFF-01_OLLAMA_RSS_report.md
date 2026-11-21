# QFEFF-01: Live Ollama & Athena 8 GB Memory Profiling Report

**Date:** 2026-11-17  
**Objective:** Phase II Priority 5 — Validate Resource Constraints Under Live Inference (`qfx-yoga`)  
**Highest Level Achieved:** **Level 3 (Runtime Verified)**

---

## 1. Runtime Configuration (`ollama.service`)
* **Active Environment:** `OLLAMA_CONTEXT_LENGTH=4096`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_KEEP_ALIVE=2m`, `OLLAMA_IGPU_ENABLE=1`, `HSA_OVERRIDE_GFX_VERSION=11.5.0`
* **Note:** `systemd-backup/ollama-8gb-override.conf` (`OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, `MemoryHigh=5G`, `MemoryMax=6G`) is not yet installed into `/etc/systemd/system/ollama.service.d/`.

---

## 2. Measured Inference Profile (`athena:latest`, `num_ctx=4096`, `num_predict=64`)
* **Baseline `ollama` daemon RSS:** `38.4 MB`
* **Post-inference `ollama` daemon RSS:** `38.9 MB` (`39.0 MB` steady-state)
* **Latency:** `7.51 s` (`eval_count: 23` tokens)
* **`ollama ps` Footprint:** `athena:latest` (`b660c55e398b`) — **`1.2 GB`** (`100% GPU` / Radeon 840M unified memory, `CONTEXT: 4096`)
* **Host RAM Headroom:** Well within the 8 GB operational ceiling (`1.2 GB` model + `39.0 MB` daemon).
