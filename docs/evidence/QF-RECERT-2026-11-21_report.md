# QuantumFlex Live Self-Verification Addendum (`QF-RECERT-2026-11-21`)

**Status:** SELF-VERIFIED ADDENDUM (BASELINE 1.1 SNAPSHOT OVER FROZEN BASELINE 1.0)  
**Captured:** `2026-11-21T22:11:00-05:00` to `2026-11-21T22:35:00-05:00`  
**Verified Base Commit:** `c9b10de8849d885a5f67e6ad12339c6465f2eb9b` (+ audit auth-gate hardening in `scripts/run_quantumflex_audit.py` and `tests/test_run_quantumflex_audit.py`)  
**Host Node:** `qfx-yoga` (`Lenovo Yoga 7 2-in-1 14AKP10`, AMD Ryzen AI 5 340 w/ Radeon 840M, 14 GiB RAM + 7.1 GiB `zram0` + 8 GiB NVMe `/swapfile`, Ubuntu 26.04.1 LTS, Pluton TPM 2.0)  
**External Certification:** NOT CLAIMED  
**Independent Third-Party Reproduction:** NOT CLAIMED (Baseline 1.0 package checksums remain 12/12 intact in `docs/verification_package/`)

---

## 1. Cryptographic Integrity & Provenance Gates

| Check | Command | Live Result |
| :--- | :--- | :--- |
| **Provenance Gate** | `~/.local/libexec/quantumflex/verify-provenance --manifest release/PROVENANCE_MANIFEST.json --sig release/PROVENANCE_MANIFEST.sig --repo-root /home/quant/mycelium` | **PASS** — Ed25519 signature VALID, **13/13** manifested artifacts byte-accurate, `VERDICT: TRUSTED -> ALLOW EXECUTION` |
| **Production Seal (`QF-PRODUCTION-01`)** | `python3 scripts/qf_production_01_ceremony.py --verify-seal` | **PASS** — `integrity_verified: true`, Ed25519 valid, **23/23** manifested artifacts match Merkle root `349f4c554841a07a...` |
| **Verification Package Checksums** | `(cd docs/verification_package && sha256sum -c MANIFEST.sha256)` | **PASS** — **12/12** artifacts `OK` |
| **Hardware Roots of Trust** | Pluton TPM 2.0 (`/dev/tpmrm0`, NV `0x1c00010`) + Titan-M3 StrongBox (`pixel-11-pro.pem`) | **PASS** — Active TPM anchor matched (`ecaf3cb1a30281ae...`); enrolled Pixel 11 Pro StrongBox PEM verified |

> **Manifest Scope Boundary:** The `13/13` provenance verification and `23/23` `QF-PRODUCTION-01` seal establish cryptographic integrity **strictly against their existing signed manifests**. They do **not** establish that newly added or modified unmanifested files (such as `scripts/run_quantumflex_audit.py`, `tests/test_run_quantumflex_audit.py`, or this addendum report) are covered by those signatures until a deliberate re-sealing ceremony includes them.

---

## 2. Live Automated Test, Policy, & Formal Verification Matrix

| Subsystem | Verification Command / Target | Live Result | Scope / Tier |
| :--- | :--- | :--- | :--- |
| **OPA Policy Membrane (Rego)** | `opa test sentinel/policies/membrane_health.rego sentinel/policies/membrane_health_test.rego -v` | **PASS — 15/15** | Level 3 (Runtime) |
| **Live OPA Dual-CBOM Gate** | `POST http://127.0.0.1:8181/v1/data/membrane/health` on `01_cbom_original.json` | **PASS — `node_status: TOXIC` (`4/20` toxic findings)** | Level 3 (Runtime) |
| **Core Assurance Invariant Suite (`QF*`)** | 9-file pytest sweep (`QFABV-01`, `QFSV-01/02/03`, `QF-ISV-01`, `QFSOV-01`, `QFRV-01`, `QFEFF-01`, `qf_audit_toxic`) | **PASS — 54/54** (`41.10s`) | Level 3/4 |
| **Formal Verification (`F* + Z3`)** | `systemd-run --user --scope -p MemoryHigh=1500M -p MemoryMax=2G -- fstar.exe formal/QuantumFlex_USDCSettler_Escrow.fst` | **PASS — All VCs discharged** (unbounded pro-rata non-dilution spec) | Mathematical Spec |
| **Bounded Symbolic Execution (`Halmos v0.3.3`)** | `QuantumFlexUSDCSettler_Halmos` (3 symbolic properties inside 2G cgroup) | **PASS — 3/3** (**54 symbolic paths** in `1.56s`: strict lock, governance floors, refund bounds) | EVM Bytecode |
| **Smart Contract Suite (`Foundry`)** | `forge test --root .worktrees/halmos-settler` (inside 2G cgroup) | **PASS — 111/111** across 9 suites (`0` failed, `0` skipped) | Level 1/2 |
| **Settlement & Circle Sandbox Suite** | 10-file settlement pytest sweep (`test_circle_sandbox_transport.py`, `test_circle_usdc_settlement.py`, etc.) | **PASS — 127/127** (`0.98s`) | Level 1/2 |
| **Audit Script Regression Suite** | `pytest tests/test_run_quantumflex_audit.py -v` | **PASS — 9/9** (`0.11s`, verifies fail-closed 401 auth gates + `--help`) | Level 1 |
| **Android Sentinel NPU Classifier** | `gradlew testDebugUnitTest --tests com.quantumflex.sentinel.BackendClassifierTest` | **PASS — 30/30** (`0` failures, `0` errors) | Level 1 (JVM) |
| **Live Integration & Security Audit** | `python3 scripts/run_quantumflex_audit.py` | **20/21 PASS (95.2%)** — 1 expected mobile sleep miss (`Pixel 11 Pro` >1.5s ping; see §4) | Level 3/4 |

---

## 3. Live Runtime, Settlement Sandbox, & Resource Snapshot

- **Systemd User Stack (`qfx-yoga`):** **20/20** persistent daemons `active (running)` + **4/4** timers `active (waiting)`, zero failed units.
- **Host Memory & Storage:** `5.2 GiB` available RAM (`14 GiB` total), `7.1 GiB` `zram0`, **`0 B` NVMe `/swapfile` used**, root filesystem `30%` used (`314 GiB` free).
- **Local AI & Cognitive Memory:** Ollama (`127.0.0.1:11434`) serving `12` local models; Athena RAG (`127.0.0.1:8001`) indexed `1,744` vectors and synthesized a live grounded query (`retrieval=MATCHES_FOUND`, `sources=1`, `7.88s`).
- **Fail-Closed Auth Gates (`qf-bot :9001`):** Unsigned `POST /api/athena/query` and unsigned `POST /api/invariant/run` both rejected with `HTTP 401 Unauthorized`; direct `evaluate_all_invariants` returned `ALLOW (4/4 passed)`.
- **Circle `ARC-TESTNET` Sandbox (Read-Only `scripts/circle_sandbox.py status`):**
  - Source wallet `54c9430f-03a5-5a7a-9627-f51870959686` (`0x57eb...56bc`, `LIVE`, `19.718942 USDC`)
  - Recipient wallet `f9a7159c-631a-5c74-b65f-c1a62a789931` (`0x2d73...765a`, `LIVE`, `0.273 USDC`)
  - Persisted intents: `3` `CONFIRMED` (`sandbox::w2w-001`, `drill::A`, `drill::B`), `2` fail-closed `FAILED` (`sandbox::self-002`, `drill::E`).
  - **Mainnet Gate:** `QuantumFlexUSDCSettler.dispatch_live_transfer` remains **fail-closed (`DENIED` / `LiveSettlementSecurityError` / `NotImplementedError`)**.

---

## 4. Explicitly Observed Limitations & Open Items (Honest Boundaries)

1. **Pixel 11 Pro Mobile Sleep & Beacon Freshness:** During the live integration audit (`22:34 EST`), `tailscale ping` to `100.108.225.93` exceeded the `1500ms` probe timeout (`Node sleeping/offline`, causing the single `1/21` audit miss), and `GET :9001/api/v1/telemetry/beacon/status` reported `state: "stale"` (`age_s: 12837`, `last_rejection: null`). Re-opening the Sentinel/Cockpit app on the Pixel restores 30s StrongBox-signed beacons.
2. **Halmos Nonlinear Division Bound:** Halmos Property 1b (`Math.ceilDiv` 256-bit nonlinear division) remains a documented SMT bitvector timeout; mathematically closed by the F\* + Z3 specification proof (`formal/QuantumFlex_USDCSettler_Escrow.fst`) and 50,000-run Foundry fuzzing, distinct from full EVM bytecode equivalence.
3. **Circle Live Recovery Drill Scope (`QF-SANDBOX-RECOVERY-001`):** Because `ARC-TESTNET` confirms within a single block, live `PENDING` polling and asynchronous on-chain `FAILED` transitions are covered by unit tests rather than live chain observation.
4. **Offline Recovery Backup:** `~/.config/qf/recovery/recovery_file_2026-11-21.dat` is locked at `0400` in a `0700` directory locally and still needs an offline physical copy (USB / cold storage).
5. **Independent Reproduction & External Audit:** Not yet performed by a second engineer on clean hardware; no external security certification is claimed.
