# Existing QuantumFlex Architecture (`EXISTING_ARCHITECTURE.md`)

**Date:** 2026-11-15  
**Scope:** Mapping of actual implemented components in `/home/quant/mycelium` vs. intended tripartite architecture  
**Governing Principle:** Preserve working functionality; clearly separate cryptographic key establishment, distributed authorization, and physical quantum experiments.

---

## 1. Architectural Separation of Concerns

Per the Master Handoff Directive, QuantumFlex separates three distinct planes that must never be conflated:

1. **Physical Quantum Experimentation & Entropy Certification (`VERIFIED` in repo):**
   - Executed offline/batch on IBM Quantum Heron r2 hardware (`ibm_kingston`, Job `dbl33e56p51s73cnltvg`, documented in `docs/TRUTH-LOG-2026-11-07-MERMIN-BELL-MOBILE-MESH.md` and `tools/verify_mermin_bell_hardware.py`).
   - Evaluates 3-qubit GHZ Mermin–Bell parity witnesses ($M_3 = 3.7032 \pm 0.0472 > 2\sqrt{2}$) for device-independent min-entropy certification ($H_{\min}(A|E) \ge 0.5374$ bits/shot).
   - **Boundary:** Classical network links (`tailscale0`, mTLS TCP `:9444`, HTTP/SSE) do **not** possess quantum entanglement or quantum monogamy.
2. **Post-Quantum & Classical Cryptographic Key Establishment (`VERIFIED` in repo):**
   - Implemented in `quantumflex/src/crypto/hybrid_kem.cpp` and `src/core/ipc_server.cpp`.
   - **Production Engine Path (`MLKem768Engine`):** Uses OpenSSL 3.5 native `EVP_PKEY` `ML-KEM-768` ($pk=1184\,\text{B}, ct=1088\,\text{B}, ss=32\,\text{B}$) over mTLS (`127.0.0.1:9444`) with QFXK binary framing (`0x12`/`0x13` handshake, `0x14` HMAC-SHA256 confirmation tag, `0x7F` fail-closed reject).
   - **Quarantined Research Path (`HybridKemEngine` under `#ifdef QUANTUMFLEX_ENABLE_LEGACY_FRODO_RESEARCH`):** Hand-written C++ matrix LWE (`FrodoKEM-976` over $\mathbb{Z}_{2^{16}}$) + OpenSSL `X25519` combined via HKDF-SHA256 (`derive_cfrg_combiner`). Explicitly quarantined from default production builds in `README.md`.
3. **Node Identity & Distributed Authorization (`PARTIALLY IMPLEMENTED`):**
   - **2-Node Signing Verified:** `src/edge_verification.py` (`QF-EDGE-TRUST-v2`, supports ECDSA P-256 and Ed25519) and `mcp_layer/qf_bot/device_auth.py` (`QF1`, supports ECDSA P-256 StrongBox only) enforce timestamp freshness ($\pm 60\text{s}$) and durable SQLite WAL nonce replay protection.
   - **Tripartite 3-of-3 Quorum Gap:** While `qfx-yoga` (Ed25519) and `qfx-pixel` (ECDSA P-256) are enrolled in `~/.config/quantumflex/devices/`, `g6pro` is not yet enrolled as an independent signing participant, and a unified 3-of-3 quorum authorization gate across `{qfx-yoga, g6pro, qfx-pixel}` is not yet wired into privileged state transitions.

---

## 2. Node-by-Node Mapping

### Node A: `qfx-yoga` (`100.72.3.123` — Lenovo Yoga 7 2-in-1)
- **Actual Implementation (`VERIFIED`):**
  - Runs Ubuntu 26.04.1 LTS (Kernel `7.0.0-43-generic`), AMD Ryzen with Microsoft Pluton TPM 2.0 (`/dev/tpmrm0`, NVRAM index `0x1c00010`, PCR 15).
  - Hosts the C++20 `quantum_flex_engine` (`127.0.0.1:9444`), `opa-immune.service` (`127.0.0.1:8181`), `amara-matrix` PostgreSQL container (`127.0.0.1:5432`), `qf-bot.service` (`127.0.0.1:9001`), `qflex-mcp.service` (`127.0.0.1:9000`), `athena-node.service` (`127.0.0.1:8001`), `amara-dashboard.service` (`127.0.0.1:8000`), and local `ollama.service` (`127.0.0.1:11434`).
  - Publishes ports `443` (HTTPS -> `9001`), `8000`, `8080`, `9000`, and `9001` to the private Tailnet via `tailscale serve`.

### Node B: `g6pro` (`100.110.134.92` — HP ProBook 450 G6)
- **Actual Implementation (`OBSERVED` on Tailnet / `UNVERIFIED` host internals):**
  - Online in `tailscale status` as `g6pro-1` (`100.110.134.92`).
  - Documented across repo handoffs with two roles: (a) Dedicated KRaft Kafka telemetry broker (`g6pro:9092` in `docs/tailscale_acl_policy.hujson`) and (b) Headless Debian 13.7 background worker & remote Ollama node (`QUANTUMFLEX_MISSION_HANDOFF.md`).
  - Notice: `QFX-HANDOFF-2026-11-13.md` lists IP `100.76.142.8` for `g6pro`, whereas live `tailscale status` and `tailscale_acl_policy.hujson` show `100.110.134.92`.
  - Direct non-interactive SSH (`ssh g6pro`) from `qfx-yoga` currently fails with `Permission denied (publickey,password)`.
  - Meanwhile, `qf-kafka-telemetry.service` on `qfx-yoga` defaults to `127.0.0.1:9092` and falls back to local JSONL spooling (`~/.local/share/quantum-flex-mycelium/telemetry_spool.jsonl`).

### Node C: `qfx-pixel` (`100.108.225.93` — Google Pixel 11 Pro)
- **Actual Implementation (`VERIFIED` local enrollment & APK code / `OBSERVED` on Tailnet):**
  - Online in `tailscale status` as `pixel-11-pro-1` (`100.108.225.93`).
  - Enrolled StrongBox P-256 public key in `/home/quant/.config/quantumflex/devices/pixel-11-pro.pem`.
  - Android/Capacitor apps (`quantumflex-mobile-sentinel` and `com.quantumflex.cockpit`) sign mutating requests to `qf-bot.service` using `X-QF-Device`, `X-QF-Timestamp`, `X-QF-Nonce`, and `X-QF-Signature` verified by `mcp_layer/qf_bot/device_auth.py`.

---

## 3. Core Subsystem Mapping

| Target Architecture Component | Existing Implementation in `/home/quant/mycelium` | Implementation Status |
| :--- | :--- | :--- |
| **Truth Log Gate ($Y = f(x - h) + k$)** | `sentinel/learning/truth_equation.py` (5-tier epistemic state machine), `src/core/verified_core.c` + `formal/QuantumFlex_Core.fst` (4-state FSM: `ACTIVE`, `QUARANTINE`, `RECOVERY`, `COLLAPSED`), `sentinel/invariant_gate.py` ($R \ge O$ + TPM anchor) | **Implemented across 3 modules**, but lacks a single unified `quantumflex-truth-gate` ternary (`+1 VERIFIED`, `0 UNKNOWN`, `-1 INVALID`) schema & provenance adapter across all services. |
| **Cryptographic Services (`quantumflex-crypto`)** | `quantumflex/src/crypto/hybrid_kem.cpp` (`MLKem768Engine` + quarantined `HybridKemEngine`), `crypto_signer.cpp`, `crypto_hasher.cpp`, `crypto_shamir.cpp`, `src/admission_receipt.py` (Ed25519), `src/edge_verification.py` (P-256/Ed25519) | **Implemented** (C++20 OpenSSL 3.5 ML-KEM-768 active; Python Ed25519/P-256 active). |
| **Ghost Node / Quarantine Sink** | `quantumflex-ghost-sink/` (Rust Axum append-only hash-chained JSONL ledger on `:19443`), `sentinel/quarantine_chamber.py`, `sentinel/policies/qf_ghost_admission.rego` | **Implemented in code & tests**; Rust `quantumflex-ghost-sink` binary is not currently listening on `:19443` in `ss -tlnp`. |
| **OPA Policy Membrane** | `sentinel/policies/*.rego` & `.wasm`, `sentinel/policies/wasm_gatekeeper.py`, `pqc-immune-daemon/membrane_health.rego`, `opa-immune.service` (`127.0.0.1:8181`) | **Implemented & Active** (`opa-immune.service` running; Wasm gatekeeper thread-safe). |
| **Telemetry & Kafka** | `scripts/qf_kafka_telemetry_forwarder.py`, `docker-compose.kafka.yml`, `quantumflex-telemetry/` (Rust PCR10 replay) | **Partially Active** (Forwarder runs on `qfx-yoga` with local JSONL spool fallback; Kafka broker on `g6pro` unverified). |
| **AI & MCP Integration** | `mcp_layer/quantum_flex_mcp.py`, `mcp_layer/circuit_breaker.py`, `mcp_layer/qf_bot/bot_server.py`, `mcp_layer/athena_api.py`, `mcp_layer/controller.py`, `mcp_layer/swarm_worker.py` | **Implemented & Active** (Bounded by `circuit_breaker.py` and `device_auth.py`). |
| **Blockchain Settlement** | `QUANTUMFLEX_RESEARCH_EVIDENCE/05_SMART_CONTRACTS/QuantumFlexUSDCSettler.sol`, `tests/test_settlement_safety.py`, `tests/test_circle_usdc_settlement.py` | **Implemented & Audited in Repo** (Enforces EIP-712, RIP-7212 P-256 signature verification, SHA-256 payload digest match, replay protection, payout cap, and fidelity/witness bounds). |
