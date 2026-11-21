# Red Hat Summit 2027 — Call for Proposals (CFP) Draft

**Submission Deadline:** November 30, 2026  
**Target Track:** AI & Platform Engineering / Edge & Security  
**Session Format:** 40-minute Technical Breakout + Live Demo  

---

## Title
**QuantumFlex: Building a Zero-Cost, Post-Quantum AI Mesh on Constrained Bare Metal**

---

## Abstract (Short — CFP Portal)
Enterprise AI platforms often assume multi-node Kubernetes clusters, managed message brokers, and cloud GPUs. **QuantumFlex** (built on the open-source Mycelium architecture) takes a different approach: distilling enterprise OpenShift engineering principles—rootless container isolation, seccomp allowlisting, OPA policy-as-code, priority-lane workload scheduling, compressed Kafka telemetry, and quantized local RAG—onto consumer bare metal under an 8 GB inference memory ceiling and zero cloud spend.

In this session, we walk through the concrete engineering trade-offs, live benchmarks, and fail-closed security invariants behind QuantumFlex, including how to enforce runtime-verified post-quantum cryptography (`ML-KEM-768` / `ML-DSA-65` via `liboqs`) without overstating unverified claims.

---

## Session Description
Organizations running AI agents and retrieval-augmented generation (RAG) on edge or developer hardware face the same failure modes as cloud-scale platforms: noisy-neighbor starvation between background indexing and interactive chat, unbounded KV-cache memory growth, unauthenticated or over-privileged agent tool execution, and bloated telemetry streams over constrained links.

Rather than deploying Kubernetes, Kueue, or Redis on an 8 GB–14 GB laptop node, QuantumFlex implements the underlying architectural patterns directly in minimal open-source primitives:

1. **Three-Boundary Rootless Agent Isolation:** Rootless Podman containers with `--read-only` root filesystems, `--network=none` default sandboxing, dropped Linux capabilities (`--cap-drop=ALL`), PID/memory/CPU limits, a custom `SCMP_ACT_ERRNO` seccomp allowlist, and an OPA sidecar (`membrane_health.rego`) acting as the authoritative admission gate.
2. **Priority-Lane MCP Orchestration:** An in-process `asyncio` priority scheduler inside `MCPToolDispatcher` enforcing five execution lanes (`INTERACTIVE_IDE > ATHENA_RAG > AGENT_EXECUTION > VECTOR_INDEXING > TELEMETRY`) with per-lane concurrency caps and bounded-queue backpressure (`QueueFullError`) that protects interactive latency without tripping circuit breakers.
3. **Compressed Kafka Telemetry:** Producer-side `lz4` and `zstd` batching in `qf_kafka_telemetry_forwarder.py` with automatic local JSONL spooling when the broker is offline.
4. **Memory-Bounded Local RAG (Athena + Ollama):** Pre-inference context bounding (`_bound_rag_context`), `num_ctx=4096`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, and `OLLAMA_NUM_PARALLEL=1` under systemd cgroup limits.
5. **Honest Post-Quantum Telemetry:** Explicit separation in telemetry payloads between `configured_kem` (`ML-KEM-768`) and `runtime_kem_verified` (`false` until a live `liboqs` session handshake succeeds).

---

## Learning Outcomes
Attendees will leave with:
1. A reusable **rootless Podman + seccomp + OPA** pattern for sandboxing untrusted AI agent tool calls on Linux hosts.
2. A lightweight **5-lane Python priority dispatcher** design that prevents background RAG indexing from starving interactive IDE/chat workloads—without adding Kubernetes or Redis.
3. Empirical **Kafka compression (`none` vs `gzip` vs `lz4` vs `zstd`)** trade-offs for JSON telemetry streams on CPU- and bandwidth-constrained links.
4. Practical **`llama.cpp` / Ollama memory-bounding techniques** (KV-cache quantization, `num_ctx` budgeting, and systemd cgroups) plus a strict verification pattern for post-quantum claims.

---

## Measured Benchmark Evidence (Captured 2026-11-17)

### 1. Kafka Telemetry Payload Compression (Offline Codec Benchmark)
Dataset: 2,000 live system-vitals JSON records in 100 batches (`1,143.45 KiB` raw), measured via `scripts/benchmark_kafka_compression.py`:

| Codec | Compressed Size | Compression Ratio | Producer CPU Time | Wall Time |
| :--- | ---: | ---: | ---: | ---: |
| `none` | 1,143.45 KiB | 1.00x | 0.01 ms | 0.01 ms |
| `gzip` | 52.23 KiB | 21.89x | 2.79 ms | 2.79 ms |
| `lz4` | 65.23 KiB | 17.53x | **0.31 ms** | 0.32 ms |
| `zstd` | **46.76 KiB** | **24.46x** | 0.78 ms | 0.79 ms |

*Key takeaway:* `lz4` reduces producer CPU ~9x vs. `gzip` while compressing 17.5x; `zstd` achieves the smallest wire footprint (24.46x) while remaining ~3.5x faster than `gzip`.

### 2. Automated Verification Suite
* `pytest` across MCP priority dispatcher, circuit breaker, server wiring, Kafka compression fallback, and Athena context-budgeting tests: **24/24 passed (0.62s)**.

### 3. Pending Live-System Benchmarks (Pre-Submission Action Items)
* **[PENDING — Live Kafka Broker]:** Pull/start `qf-kafka-broker` (`confluentinc/cp-kafka:7.6.0` on `127.0.0.1:9092`) and run:
  ```bash
  /home/quant/mycelium/venv/bin/python3 scripts/benchmark_kafka_compression.py --live --count 2000
  ```
* **[PENDING — Ollama 8 GB Override]:** Install [ollama-8gb-override.conf](file:///home/quant/mycelium/systemd-backup/ollama-8gb-override.conf) to `/etc/systemd/system/ollama.service.d/quantumflex-8gb.conf`, run `sudo systemctl daemon-reload && sudo systemctl restart ollama`, and record `ollama ps` + `MemoryCurrent` under a `/query` load test. (Current `ollama.service` has `OLLAMA_CONTEXT_LENGTH=4096`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_KEEP_ALIVE=2m`, with `MemoryHigh=infinity` / `MemoryMax=infinity`.)

---

## Speaker Bio (Draft Template)
> **[Speaker Name]** is the architect of QuantumFlex / Mycelium, focusing on sovereign, zero-cloud-spend AI infrastructure, rootless Linux workload isolation, and post-quantum cryptographic admission control on constrained edge hardware.
