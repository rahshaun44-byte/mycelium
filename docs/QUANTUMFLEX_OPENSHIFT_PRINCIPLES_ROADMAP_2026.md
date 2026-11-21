# QuantumFlex Architecture Roadmap: Enterprise Principles on Constrained Bare Metal

**Date:** 2026-11-17
**Target Hardware Ceiling:** 8 GB RAM (Yoga 7 / consumer bare metal), zero cloud spend
**CFP Deadline:** November 30, 2026 (Red Hat Summit 2027)

---

## Executive Summary

QuantumFlex adopts enterprise orchestration principles (isolation, priority scheduling, bounded queues, policy-as-code, compressed streaming telemetry, and memory-bounded inference) without introducing OpenShift, Kubernetes, Kueue, or Redis.

| Initiative | Priority | Status | Primary Target |
| :--- | :--- | :--- | :--- |
| 1. Agent Sandboxing (Rootless Podman + Seccomp + OPA) | Critical | **Implemented** | [launch_immune_pod.sh](file:///home/quant/mycelium/mcp_layer/launch_immune_pod.sh), [launch_agent_sandbox.sh](file:///home/quant/mycelium/mcp_layer/security/launch_agent_sandbox.sh), [seccomp-agent-worker.json](file:///home/quant/mycelium/mcp_layer/security/seccomp-agent-worker.json) |
| 2. Priority Workload Dispatcher | High | **Implemented** | [dispatcher.py](file:///home/quant/mycelium/mcp_layer/dispatcher.py), [test_mcp_dispatcher_priority.py](file:///home/quant/mycelium/tests/test_mcp_dispatcher_priority.py) |
| 3. Kafka Telemetry Compression (`lz4` vs `zstd`) | High | Planned | [qf_kafka_telemetry_forwarder.py](file:///home/quant/mycelium/scripts/qf_kafka_telemetry_forwarder.py), [docker-compose.kafka.yml](file:///home/quant/mycelium/docker-compose.kafka.yml) |
| 4. Athena 8 GB RAM & KV-Cache Tuning | High | Planned | [athena-node.service](file:///home/quant/mycelium/systemd-backup/athena-node.service), [athena_api.py](file:///home/quant/mycelium/mcp_layer/athena_api.py) |
| 5. Red Hat Summit 2027 CFP & Live Demo | Critical | Planned | Due Nov 30, 2026 |

---

## Step 1: Agent Isolation (Completed)

Three isolation boundaries are enforced for rootless Podman execution:
1. **Filesystem:** `--read-only` rootfs with explicit `--tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m` (and explicit `:ro,Z` / `:rw,Z` mounts only when requested).
2. **Network:**
   - Untrusted agent tasks use [launch_agent_sandbox.sh](file:///home/quant/mycelium/mcp_layer/security/launch_agent_sandbox.sh) with `--network=none` (deny-by-default).
   - The immune pod ([launch_immune_pod.sh](file:///home/quant/mycelium/mcp_layer/launch_immune_pod.sh)) shares a pod-local `127.0.0.1` namespace strictly between `qflex-opa-sidecar`, `qflex-cbom-theia`, and `qflex-pqc-worker`.
3. **Kernel:** `--cap-drop=ALL`, `--security-opt no-new-privileges:true`, `--pids-limit`, `--memory`, `--cpus`, and `--security-opt seccomp=mcp_layer/security/seccomp-agent-worker.json`.

**Policy Enforcement:** OPA (`qflex-opa-sidecar` + `pqc-immune-daemon/membrane_health.rego`) remains the authoritative admission gate rather than prompt instructions.

---

## Step 2: Priority Scheduling & Bounded Queues (Completed)

[`MCPToolDispatcher`](file:///home/quant/mycelium/mcp_layer/dispatcher.py) now enforces a 5-tier [`WorkloadPriority`](file:///home/quant/mycelium/mcp_layer/dispatcher.py) hierarchy with per-lane concurrency caps and a bounded queue (`QueueFullError` on saturation, without tripping `AgentCircuitBreaker`):

1. `INTERACTIVE_IDE = 1` (IDE autocomplete & chat)
2. `ATHENA_RAG = 2` (Interactive RAG queries)
3. `AGENT_EXECUTION = 3` (Default agent tool calls)
4. `VECTOR_INDEXING = 4` (Capped at 1 concurrent lane slot)
5. `TELEMETRY = 5` (Capped at 1 concurrent lane slot)

**Validation:** Verified by `tests/test_mcp_dispatcher_priority.py`, `tests/test_mcp_server_wiring.py`, and `tests/test_mcp_circuit_breaker.py` (17/17 passing).

---

## Step 3: Kafka Telemetry Compression Benchmark

[qf_kafka_telemetry_forwarder.py](file:///home/quant/mycelium/scripts/qf_kafka_telemetry_forwarder.py) uses `kafka-python-ng==2.2.3` targeting `qf-telemetry` on `127.0.0.1:9092`.

### Implementation Plan
1. Add `QF_KAFKA_COMPRESSION` env var (`none`, `lz4`, `zstd`) to `KafkaProducer(...)` in `scripts/qf_kafka_telemetry_forwarder.py` and `systemd-backup/qf-kafka-telemetry.service`.
2. Install `lz4` and `zstandard` Python codecs in the virtualenv and pin them in `requirements.txt`.
3. Run a 3-way benchmark (`none` vs `lz4` vs `zstd`) sending 10,000 representative vitals payloads over Tailscale, recording:
   - Producer CPU % and RSS (`ps` / `/proc/self/status`)
   - Tailscale interface bytes (`ip -s link show tailscale0`)
   - Kafka log segment size on disk
   - End-to-end consumer lag/latency in `api_node/kafka_consumer.py`

---

## Step 4: Athena Memory Management (8 GB Hard Ceiling)

`llama.cpp` / Ollama `mmap` maps model weights from disk, **not** KV caches. Under an 8 GB RAM ceiling:
1. Enable quantized KV caches and Flash Attention in the Ollama systemd unit:
   ```ini
   Environment=OLLAMA_FLASH_ATTENTION=1
   Environment=OLLAMA_KV_CACHE_TYPE=q8_0
   Environment=OLLAMA_MAX_LOADED_MODELS=1
   Environment=OLLAMA_NUM_PARALLEL=1
   ```
2. Cap `num_ctx` per request (e.g., `4096` for interactive RAG) and summarize/prune conversation history before inference.
3. Keep `athena-node.service` clamped (`MemoryHigh=512M`, `MemoryMax=768M`, `CPUQuota=25%`) so the FastAPI wrapper cannot compete with inference RSS.

---

## Step 5: Red Hat Summit 2027 CFP Plan (Due Nov 30, 2026)

### Working Title
**QuantumFlex: Building a Zero-Cost, Post-Quantum AI Mesh on Bare Metal**

### Core Narrative
Instead of deploying OpenShift, Kubernetes, and Redis on cloud VMs, QuantumFlex distills enterprise AI platform principles—rootless container isolation, seccomp, OPA admission control, priority-lane scheduling, compressed Kafka telemetry, and quantized local RAG—onto an 8 GB consumer laptop mesh with zero cloud spend.

### PQC Integrity Rule
Only describe the mesh as *post-quantum* alongside verifiable runtime evidence:
- `qf_kafka_telemetry_forwarder.py` explicitly separates `configured_kem` (`ML-KEM-768`) from `runtime_kem_verified` (`False` until a live `liboqs` session handshake succeeds).
- The live demo must show an actual `ML-KEM-768` / `ML-DSA-65` handshake from `qflex-pqc-worker` and OPA policy enforcement via `membrane_health.rego`.

### 6-Part Live Demo Script (5 Minutes)
1. **Constrained Bare-Metal Baseline:** Show 8 GB RAM budget, systemd cgroup clamps, and zero cloud endpoints.
2. **Rootless Agent Isolation:** Launch a sandboxed tool call via `launch_agent_sandbox.sh` (`--read-only`, `--network=none`, `--cap-drop=ALL`, custom seccomp) and show OPA denying an unauthorized action.
3. **Priority Scheduling Under Load:** Flood `VECTOR_INDEXING` and `TELEMETRY` lanes while firing an `INTERACTIVE_IDE` query—show zero starvation.
4. **Kafka Telemetry Compression:** Compare `none` vs `lz4`/`zstd` wire bytes and CPU on `qf-telemetry`.
5. **Hardware-Constrained Athena RAG:** Query local docs with `q8_0` KV cache and `num_ctx` bounds within the 8 GB ceiling.
6. **Verified PQC Handshake:** Trigger `qflex-pqc-worker` `ML-KEM-768` handshake and show `runtime_kem_verified: true` in telemetry.

### Timeline to Nov 30, 2026
* **Nov 17–20:** Complete Step 3 (Kafka `lz4` vs `zstd` benchmark) and Step 4 (Ollama KV-cache tuning).
* **Nov 21–24:** Capture reproducible benchmark numbers (RAM RSS, latency p95, Tailscale bytes, seccomp/OPA deny logs) + verify live `ML-KEM-768` handshake.
* **Nov 25–28:** Draft and review CFP abstract, 3-bullet takeaways, and architecture diagram.
* **Nov 29–30:** Submit Red Hat Summit 2027 CFP before deadline.
