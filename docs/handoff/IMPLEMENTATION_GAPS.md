# Security & Implementation Gaps (`IMPLEMENTATION_GAPS.md`)

**Date:** 2026-11-15  
**Objective:** Prioritize security gaps in the existing QuantumFlex implementation to guide incremental hardening without rebuilding working systems.

---

## 1. Priority Security & Architectural Gaps

### GAP-01: Fragmented Truth Log Gate & Missing Unified Ternary Contract (`HIGH`)
- **Existing Behavior:**
  - `sentinel/learning/truth_equation.py` implements a 5-tier epistemic model (`TIER_1_VERIFIED` through `TIER_5_SUPERSEDED`).
  - `src/core/verified_core.c` implements a 4-state C FSM (`ACTIVE`, `QUARANTINE`, `RECOVERY`, `COLLAPSED`) over `COMPLIANT / DEGRADED / TOXIC / SUPERVISOR_UNREACHABLE`.
  - `sentinel/policies/qf_ghost_admission.rego` outputs `ADMIT / QUARANTINE / DENY_CAPACITY_EXCEEDED`.
  - `sentinel/invariant_gate.py` outputs boolean `allow` + `ADMIT / DENY`.
- **Identified Weakness:**
  - There is no unified `quantumflex-truth-gate` evaluation contract enforcing the canonical 13-field observation schema (`event_id`, `timestamp`, `source_node`, `source_service`, `event_type`, `observed_value`, `expected_baseline`, `deviation`, `evidence_reference`, `confidence`, `classification`, `decision`, `policy_version`), strict evidence provenance classes (`DIRECT_MEASUREMENT`, `SIGNED_MACHINE_REPORT`, `SOFTWARE_DERIVED`, `THIRD_PARTY_ADVISORY`, `AI_INFERENCE`, `HUMAN_ASSERTION`), and the three-valued decision logic (`+1 VERIFIED`, `0 UNKNOWN`, `-1 INVALID`).
- **Hardening Target (Phase 1):**
  - Build a non-breaking adapter/service layer (`core/truth_gate/` or `src/truth_gate.py`) that wraps existing OPA/Wasm and C/Python evaluators into the canonical 3-state (`VERIFIED`, `UNKNOWN`, `INVALID`) contract and rejects AI inferences masquerading as hardware measurements.

### GAP-02: Asymmetrical Node Identity & Missing 3-of-3 Quorum Engine (`HIGH`)
- **Existing Behavior:**
  - `mcp_layer/qf_bot/device_auth.py` only accepts `ec.SECP256R1` (Pixel StrongBox) and rejects `Ed25519` (`qfx-yoga`).
  - `src/edge_verification.py` accepts both `SECP256R1` and `Ed25519`, but only `pixel-11-pro.pem` (`qfx-pixel`) and `qfx-yoga.pem` are enrolled in `~/.config/quantumflex/devices/`.
  - `g6pro` has no enrolled device key (`g6pro.pem`), and there is no 3-of-3 distributed authorization check requiring signed approvals from all three trust domains (`qfx-yoga`, `g6pro`, `qfx-pixel`) for privileged state transitions.
- **Hardening Target (Phase 1 & Phase 3):**
  - Standardize node/service identity schemas across all three nodes, enroll `g6pro` once SSH/key ceremony is authorized, and implement deterministic 3-of-3 quorum verification with freshness, replay protection, policy-version binding, and fail-closed `DENY` on missing/stale participants.

### GAP-03: Custom Experimental `FrodoKEM-976` Implementation in `hybrid_kem.cpp` (`MEDIUM-HIGH`)
- **Existing Behavior:**
  - `quantumflex/src/crypto/hybrid_kem.cpp` lines 158–418 contain a hand-written C++ matrix LWE implementation (`frodo976_keygen`, `frodo976_encapsulate`, `frodo976_decapsulate`) where matrix $A$ is expanded as a 1D vector `a_vec` (`FRODO_N * sizeof(uint16_t)`) rather than a full $976 \times 976$ matrix via AES-128/SHAKE128 per the official FrodoKEM specification, and noise is sampled mod 3 (`(nibble % 3) - 1` biased nibbles $0..15$).
  - Fortunately, this code is guarded behind `#ifdef QUANTUMFLEX_ENABLE_LEGACY_FRODO_RESEARCH` and noted as quarantined in `README.md`, while active production uses OpenSSL 3.5 `MLKem768Engine`.
- **Identified Weakness:**
  - If `QUANTUMFLEX_ENABLE_LEGACY_FRODO_RESEARCH` is ever enabled in an agility fallback profile, the hand-rolled `frodo976_*` functions do **not** implement standard FrodoKEM-976-AES (neither standard matrix expansion nor standard discrete Gaussian CDF table sampling) and reduce the LWE instance to a rank-1 vector product (`a_vec[i] * S[...]`), which is trivially invertible!
  - Furthermore, in `derive_cfrg_combiner` (lines 541–549), `salt` is initialized to 32 zero bytes and only populated if `EVP_MD_CTX_new()` succeeds (missing error check if `mdctx` is null).
- **Hardening Target (Phase 2):**
  - Keep the hand-written `frodo976_*` code strictly disabled/quarantined in production, document this exact cryptographic finding in the assurance register, enforce `kem_check` on all OpenSSL EVP return values, and if FrodoKEM is enabled in the future, bind only to a validated upstream implementation (`liboqs`) rather than the rank-1 custom stub.

### GAP-04: OPA `fetch_threat_flags()` Fail-Open Under `--profile agility` (`MEDIUM`)
- **Existing Behavior:**
  - As documented in `OPA_FAILURE_ANALYSIS.md`, `pqc-immune-daemon/immune_daemon.py` calls `fetch_threat_flags(..., required=cbom.get("requested_profile") == "fips_strict")`. Because `immune-daemon.service` runs with `--profile agility`, an unreachable `/v1/data/threat_flags` endpoint is silently ignored during Wasm evaluation.
  - Additionally, `#ExecStartPre=...verify-provenance...` is commented out in `immune-daemon.service`.
- **Hardening Target (Phase 1 / Phase 5):**
  - Fail closed (or transition to `UNKNOWN` / degraded quarantine) when dynamic threat flags cannot be fetched from OPA, and re-enable provenance pre-flight checks once verified.

### GAP-05: Duplicate Unencrypted Tailnet Port Exposure & Unauthenticated Telemetry Services (`MEDIUM`)
- **Existing Behavior:**
  - `tailscale serve` exposes `qf-bot.service` (`127.0.0.1:9001`) on **both** `https://...:443` and raw `tcp://...:9001`, plus `8000` (`amara-dashboard`), `8080` (`api-node`), and `9000` (`qflex-mcp`) to the tailnet.
  - `docker-compose.kafka.yml` configures Kafka listeners as `PLAINTEXT` without SASL/mTLS or `max.decompressed.message.bytes` bounds.
  - `quantumflex-ghost-sink` (`127.0.0.1:19443`) is not currently running as an active service.
- **Hardening Target (Phase 4 & Phase 5):**
  - Ensure all UNKNOWN telemetry routes into the active `quantumflex-ghost-sink` hash-chained ledger, bound Kafka message/decompression limits, and review retiring duplicate raw TCP `9001` exposure on `tailscale0` in favor of HTTPS `443`.
