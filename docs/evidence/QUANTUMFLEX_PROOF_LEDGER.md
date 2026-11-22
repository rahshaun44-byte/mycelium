# QuantumFlex Proof Ledger: Personal Engineering Baseline 1.0

**Status:** PERSONAL ENGINEERING BASELINE 1.0 (FROZEN)  
**Baseline Captured:** 2026-11-17T06:36:00-05:00  
**Git Baseline Commit:** `2d33a0d29a8d9e333047c93eb484bb3067761257`  
**Development State:** FROZEN  
**Security & Invariant Testing:** PASSED (54/54 tests self-verified)  
**Hardware Identity Verification:** PASSED (Titan M3 StrongBox P-256 enrolled)  
**Evidence Integrity:** PASSED (13/13 SHA-256 manifest entries verified)  
**Operator Signature:** VERIFIED (Ed25519 detached signature in `quantumflex-verification`)  
**External Certification:** NOT CLAIMED  
**Independent Reproduction:** NOT CLAIMED (Packaged & ready for handover)  

**Anchor Definition:** *QuantumFlex is a sovereign computing paradigm for building, operating, and coordinating intelligent systems on physically controlled hardware, using cryptographic authority and deterministic policy enforcement instead of centralized cloud trust.*

---

## 1. Verified Hardware & Software Baseline
* **Host Node (`qfx-yoga`):** `Linux quant-Yoga-7-2-in-1-14AKP10 7.0.0-43-generic #43-Ubuntu SMP PREEMPT_DYNAMIC x86_64 GNU/Linux`
* **Python / Pytest:** `3.14.4` (`/home/quant/.venv/bin/python3`), `pytest 9.1.1`
* **Container Runtime:** `podman version 5.7.0` (`Host.Security.Rootless = true`)
* **Policy Engine:** `/home/quant/.local/bin/opa` (`Version: 0.68.0`, commit `db53d77c482676fadd53bc67a10cf75b3d0ce00b`)
* **Local Models (Ollama `127.0.0.1:11434`):** `athena:latest` (`986 MB`), `amara:latest` (`4.7 GB`), `nomic-embed-text:latest` (`274 MB`), `qwen2.5-coder:1.5b`, `qwen2.5-coder:7b`

---

## 2. Reproducible Sweep Commands & Results

### A. Consolidated `QF*` Pytest Sweep
```bash
/home/quant/mycelium/venv/bin/pytest \
  tests/test_qfabv01_authority_boundary.py \
  tests/test_qfsv01_hardware_identity.py \
  tests/test_qfsv02_execution_isolation.py \
  tests/test_qfsv03_policy_membrane.py \
  tests/test_qf_isv01_integrated_security.py \
  tests/test_qfsov01_zero_wan.py \
  tests/test_qfrv01_partition_recovery.py \
  tests/test_qfeff01_resource_efficiency.py \
  -v
```
* **Result:** **32 passed in 16.52s** (0 failed, 0 skipped).

### B. Native OPA Rego Suite
```bash
/home/quant/.local/bin/opa test \
  sentinel/policies/membrane_health.rego \
  sentinel/policies/membrane_health_test.rego -v
```
* **Result:** **PASS: 15/15**.

---

## 3. Evidence & Assurance Classification Framework

### A. Honest Verification Tiers
* **Self-Verified:** Executed, measured, and cryptographically recorded by the operator on local bare-metal silicon. Claims reflect direct empirical outputs, not external certification.
* **Independently Reproduced:** Executed and corroborated by a second engineer on clean, isolated hardware using published reproduction artifacts.
* **Formally Certified:** Audited and certified by a recognized external regulatory or certification body.

### B. Empirical Technical Levels
To prevent unit or integration passes from being overstated as physical/production proof, every milestone is tagged with its technical scope:
* **Level 1 — Unit verified:** Individual component behavior.
* **Level 2 — Integration verified:** Multiple components working together.
* **Level 3 — Runtime verified:** Actual local services and containers (`opa`, `podman`, `ollama`).
* **Level 4 — Physical verified:** Real hardware and network silicon (Titan M3 StrongBox, multi-node Tailscale, physical host resources).
* **Level 5 — Operational verified:** Sustained operation under realistic workloads.

---

## 4. Milestone Evidence Ledger

| Milestone | Objective | Highest Level | Pytest / Rego Result | Evidence Report | Environmental Dependencies |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **QFABV-01** | Authority boundary | **Level 3 (Runtime)** | **6/6** passed | [QFABV-01_report.md](file:///home/quant/mycelium/docs/evidence/QFABV-01_report.md) | Live `opa 0.68.0`, `qsef_execution.rego` |
| **QFSV-01** | Hardware identity | **Level 4 (Physical)** | **5/5** pytest + StrongBox v400 + `7` nonces | [QFSV-01_report.md](file:///home/quant/mycelium/docs/evidence/QFSV-01_report.md), [QFSV-01_LEVEL4_PHYSICAL_report.md](file:///home/quant/mycelium/docs/evidence/QFSV-01_LEVEL4_PHYSICAL_report.md) | `65290DLKX002JD` (`STRONGBOX=2`, 5-cert Google root chain) + Tailscale (`100.108.225.93`) |
| **QFSV-02** | Execution isolation | **Level 3 (Runtime)** | **5/5** passed | [QFSV-02_report.md](file:///home/quant/mycelium/docs/evidence/QFSV-02_report.md) | Rootless `podman 5.7.0`, `python:3.12-slim`, `seccomp-agent-worker.json` |
| **QFSV-03** | Policy membrane | **Level 3 (Runtime)** | **4/4** pytest + **15/15** Rego | [QFSV-03_report.md](file:///home/quant/mycelium/docs/evidence/QFSV-03_report.md) | Live `opa 0.68.0`, `membrane_health.rego`, `qsef_execution.rego` |
| **QF-ISV-01** | Integrated security | **Level 3 (Runtime)** | **1/1** test (8/8 scenarios) | [QF-ISV-01_report.md](file:///home/quant/mycelium/docs/evidence/QF-ISV-01_report.md) | Live `opa 0.68.0` + rootless `podman 5.7.0` |
| **QFSOV-01** | Zero-WAN sovereignty | **Level 3 (Runtime)** | **5/5** passed | [QFSOV-01_report.md](file:///home/quant/mycelium/docs/evidence/QFSOV-01_report.md) | Live Ollama (`11434`), Athena (`8001`), Postgres (`5432`), OPA, Podman |
| **QFRV-01** | Partition & recovery | **Level 2 (Integration)** | **4/4** passed | [QFRV-01_report.md](file:///home/quant/mycelium/docs/evidence/QFRV-01_report.md) | `AgentCircuitBreaker`, `ApprovalManager`, `AuditLogger`, `_FakeKafkaProducer` |
| **QFKAFKA-01** | Live Kafka & compression | **Level 3 (Runtime)** | `2000` msgs/codec + `5/5` live replay | [QFKAFKA-01_LIVE_report.md](file:///home/quant/mycelium/docs/evidence/QFKAFKA-01_LIVE_report.md) | Live `qf-kafka-broker` (`cp-kafka:7.6.0` on `127.0.0.1:9092`) |
| **QFEFF-01** | Live Ollama 8 GB profile & bounded load | **Level 3 (Runtime)** | **2/2** pytest + sustained load (`991.8 MB` peak) | [QFEFF-01_RESOURCE_EFFICIENCY_report.md](file:///home/quant/mycelium/docs/evidence/QFEFF-01_RESOURCE_EFFICIENCY_report.md) | Live `ollama` (`athena:latest`, `amara:latest`, Radeon 840M/860M) |
| **QFRV-02** | 3-node Tailscale probe | **Level 4 (Reachability)** | `g6pro-1` `7ms`, `pixel` `192ms` | [QFRV-02_MESH_STATUS_report.md](file:///home/quant/mycelium/docs/evidence/QFRV-02_MESH_STATUS_report.md) | Live Tailscale mesh (`100.72.3.123`, `100.110.134.92`, `100.108.225.93`) |
| **QF-SAN-01**| Independent Sanitization & Cryptographic Integrity | **Level 3 (Runtime)** | **54/54** pytest + dual CBOM + exception audit | [QF-SAN-01_SANITIZATION_report.md](file:///home/quant/mycelium/docs/evidence/QF-SAN-01_SANITIZATION_report.md) | Live OPA `8181`, `tools/qf_audit.py`, `membrane_health.rego`, dual CBOM |
| **QF-VER-01**| Evidence Packaging & Detached Attestation Sealing | **Level 3 (Runtime)** with Level 4 Anchors | **13/13** SHA-256 manifest + Ed25519 signature | [REPRODUCIBILITY.md](file:///home/quant/mycelium/docs/verification_package/REPRODUCIBILITY.md) | `docs/verification_package/` (`MANIFEST.sha256`, `MANIFEST.sha256.sig`) |

---

## 5. Explicitly Unproven / Outstanding Items
These items are **not** yet proven at physical/production scale and remain the focus of the validation-and-hardening phase:
1. **Independent Third-Party Clean-Checkout Reproduction (Pending):** A second operator on a clean, isolated machine executing `docs/verification_package/REPRODUCIBILITY.md` to independently verify signature, manifest, and test suites.
2. **Cross-node Kafka & Ollama on `g6pro-1` (Frozen):** `g6pro-1` (`100.110.134.92`) is reachable (`7ms`, SSH `22` open), but SSH key access and Tailscale-bound `11434`/`9092` services are frozen until deliberately resumed.
3. **Host-level WAN disconnection:** Full physical uplink/route drop test (beyond socket-level `WAN_BLOCKED` + Podman `--network=none`).
4. **Hard cgroup systemd limits install:** Installing [ollama-8gb-override.conf](file:///home/quant/mycelium/systemd-backup/ollama-8gb-override.conf) to `/etc/systemd/system/ollama.service.d/quantumflex-8gb.conf` (`MemoryHigh=5G`, `MemoryMax=6G`) pending `sudo` credentials. Software-level memory ceiling is empirically verified under 1 GB peak.
5. **Threat Intelligence Remote Provenance:** Live threat flags are currently locally bound to `sentinel/policies/threat_flags.json` (SHA256 `56290a21...`); external cryptographic signing and remote rotation protocols are deferred to Phase 2.

---

## 6. Baseline 1.1 Addendum — Live Self-Verification Re-Check (2026-11-21)

*Note: Sections 1–5 above remain frozen as Personal Engineering Baseline 1.0 (`2d33a0d`, 2026-11-17). This addendum records the live self-verification sweep executed on `2026-11-21` at commit `c9b10de` (+ fail-closed audit auth-gate hardening). **External Certification: NOT CLAIMED. Independent Reproduction: NOT CLAIMED.***

| Milestone | Objective | Highest Level | Live Verified Result (2026-11-21) | Evidence Report |
| :--- | :--- | :--- | :--- | :--- |
| **QF-RECERT-2026-11-21** | Full Baseline 1.0 regression + provenance & seal integrity | **Level 3/4 (Runtime + Physical)** | `verify-provenance` **13/13** (`TRUSTED`), `QF-PRODUCTION-01` seal **23/23** (`349f4c55...`), package **12/12** SHA-256, OPA **15/15**, `QF*` **54/54**, integration audit **20/21** (`95.2%`; Pixel sleeping) | [QF-RECERT-2026-11-21_report.md](file:///home/quant/mycelium/docs/evidence/QF-RECERT-2026-11-21_report.md) |
| **QF-FORMAL-01** | Smart-contract escrow mathematical & symbolic verification | **Formal Spec + EVM Symbolic** | **F\* + Z3** unbounded non-dilution proof discharged (`QuantumFlex_USDCSettler_Escrow.fst`), **Halmos v0.3.3** **3/3** (54 paths), **Foundry** **111/111** (all run inside 2G cgroup) | [HALMOS_BOUNDED_SYMBOLIC_VERIFICATION.md](file:///home/quant/mycelium/docs/evidence/settler_hardening_01/HALMOS_BOUNDED_SYMBOLIC_VERIFICATION.md) |
| **QF-SANDBOX-RECOVERY-001** | Crash-safe Circle W3S `ARC-TESTNET` transport & recovery drill | **Level 3 + Live Testnet** | **127/127** settlement pytest, **12/12** live `ARC-TESTNET` recovery drill verified via Arc RPC `eth_getLogs`; production `dispatch_live_transfer` remains fail-closed (`DENIED`) | [QF-SANDBOX-RECOVERY-001_20261122T012129Z.json](file:///home/quant/mycelium/docs/evidence/QF-SANDBOX-RECOVERY-001_20261122T012129Z.json) |
| **QF-NPU-TRUTH-01** | Android Tensor G6 NPU truth-classifier & upstream field report | **Level 1 (JVM) + Level 4 (Device Field Report)** | **30/30** `BackendClassifierTest` JVM tests passing; upstream report live on `google-ai-edge/LiteRT-LM#4183` | [QF-RECERT-2026-11-21_report.md](file:///home/quant/mycelium/docs/evidence/QF-RECERT-2026-11-21_report.md) |

