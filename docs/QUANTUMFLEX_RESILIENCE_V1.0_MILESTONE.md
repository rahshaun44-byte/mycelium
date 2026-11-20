# QUANTUMFLEX RESILIENCE v1.0 — MILESTONE CERTIFICATION RECORD
**Date / Timestamp:** 2026-11-17T21:55:00Z  
**Host Architecture:** `qfx-yoga` (Lenovo Yoga 7 2-in-1 14AKP10, AMD Ryzen AI 5 340, 14 GiB RAM, Ubuntu 26.04)  
**Worker Architecture:** `g6pro` (HP ProBook 450 G6, Intel Core i5-8265U, 7.4 GiB RAM, Debian 13 Trixie)  
**Tactical Key Node:** `qfx-pixel` (Google Pixel 11 Pro, Android 17, Titan M3 StrongBox `qf-operator-key`)  
**Network Perimeter:** Sovereign WireGuard Mesh (`tailad5805.ts.net`), Zero WAN ingress, 1:1 Injective Node-to-IP Binding.

---

## 1. Verified Architecture & Separation of Responsibilities

```text
                               QUANTUMFLEX CLUSTER v1.0
                                          │
                 ┌────────────────────────┴────────────────────────┐
                 ▼                                                 ▼
     [qfx-yoga: ORCHESTRATOR]                            [g6pro: WORKER & BROKER]
      • Tailscale: 100.72.3.123                           • Tailscale: 100.110.134.92
      • Primary Host Engine & Orchestration               • Headless Worker & Event Broker
      • Amara (7.6B) & Athena (1.5B/7.6B) RAG             • Qwen 2.5 Coder (1.5B) Inference
      • MCP Dispatcher & Priority Scheduler               • Nomic Embed Text (137M) Embeddings
      • Authoritative Mesh Registry                       • Apache Kafka KRaft (9092)
      • Safe Harbor Fallback Target                       • Rootless Podman Auto-Restart
                 │                                                 │
                 └────────────────────────┬────────────────────────┘
                                          │
                         [qfx-pixel: MOBILE_SIGNER]
                          • Tailscale: 100.108.225.93
                          • Hardware Key Storage (Titan M3 StrongBox)
                          • Out-of-Band Auth / Tactical HUD
                          • Role: MOBILE_SIGNER (Exempt from compute)
```

---

## 2. Four Core Invariants Certified

1. **IP Exclusivity & Anti-Aliasing Gate:**
   - Under no circumstances may two devices be active with the same IP simultaneously in the topology.
   - Pinned cryptographic keys (`nodekey:...`), ARP neighbor checks, and active lease mutex.
2. **Decoupled Service Health (Connected ≠ Available ≠ Authorized ≠ Safe):**
   - Node reachability is completely independent of service responsiveness.
   - Kafka failure on `g6pro` does not kill Ollama on `g6pro`.
   - Ollama failure on `g6pro` does not kill Kafka on `g6pro`.
3. **Multi-Tier Workload Suitability & Safe Harbor Fallback:**
   - Interactive IDE offloads to `g6pro` (1.5B) $\rightarrow$ falls back transparently to `qfx-yoga` local loopback.
   - Heavy 7B models strictly pinned to `qfx-yoga` (14 GiB RAM) $\rightarrow$ never permitted to overflow to `g6pro` (8 GiB RAM).
4. **External Dependency Isolation:**
   - Upstream WAN DNS resolution failures and Google Cloud Code API timeouts cannot cascade into or destabilize the internal mesh.
   - Exponential backoff with randomized jitter prevents retry storms.

---

## 3. Physical Hardware Validation Evidence

| Test Scenario | Target Service | Injected Event | Verified Reaction | Real Latency | Audit Status |
|---|---|---|---|---|---|
| **Remote Neural Inference** | `g6pro::ollama` | Normal dispatch (IDE Priority) | Qwen 2.5 Coder 1.5B executed remotely | `3156.57ms` | `APPROVED` (`destination: g6pro`) |
| **Worker Inference Fallback** | `g6pro::ollama` | Simulated service degradation | Seamless local fallback executed on Yoga | `512.18ms` | `FALLBACK_ENGAGED` (`destination: qfx-yoga`) |
| **Worker Recovery & Re-Admission** | `g6pro::ollama` | Degradation cleared, probe passes | Router re-admitted `g6pro` as primary | `< 2.0s` | `APPROVED` (`destination: g6pro`) |
| **Live Kafka Broker Partition** | `g6pro::kafka` | Podman container stopped | Telemetry spooled to local JSONL; Inference on `g6pro` continued 100% | `13.5ms` | `FALLBACK_ENGAGED` (`destination: qfx-yoga:9092`) |
| **Broker Auto-Restart & Recovery** | `g6pro::kafka` | Container restarted, port 9092 open | Telemetry resumed to KRaft broker | `< 1.0s` | `APPROVED` (`destination: g6pro:9092`) |
| **Host Reboot & WireGuard Recovery** | `g6pro` host | Hardware `sudo reboot` | Drop caught (T+23s), Tailscale reconnected (T+50s), Kafka retry override succeeded, full stack recovered | `50.0s` | Full life-cycle logged in `mesh_audit_ledger.jsonl` |

---

## 4. Regression Test Suite Baseline

**38/38 passing tests in 0.36 seconds:**
- `tests/test_mesh_control_plane.py`: 9 passed
- `tests/test_ip_collision_guard.py`: 7 passed
- `tests/test_mesh_discovery.py`: 3 passed
- `tests/test_mesh_registry.py`: 3 passed
- `tests/test_mesh_router.py`: 6 passed
- `tests/test_dependency_sentinel.py`: 4 passed
- `tests/test_qf_resilience_certification.py`: 6 passed

---

## 5. Checkpoint Verification Artifacts
- **Primary Source Modules:**
  - `mcp_layer/ip_collision_guard.py` (Identity, exclusivity, ARP gate)
  - `mcp_layer/mesh_discovery.py` (NodeRole classification, service probing)
  - `mcp_layer/mesh_registry.py` (Authoritative state, sticky quarantine, heartbeat TTL)
  - `mcp_layer/mesh_router.py` (Model suitability, multi-tier fallback, dual-write ledger)
  - `mcp_layer/dependency_sentinel.py` (Independent DNS/WAN/API failure domains)
- **Durable Audit Checkpoint:**
  - `logs/checkpoints/mesh_audit_ledger_v1.0_checkpoint.jsonl`
- **CLI Dashboard Tool:**
  - `scripts/qf_mesh_status.py`
