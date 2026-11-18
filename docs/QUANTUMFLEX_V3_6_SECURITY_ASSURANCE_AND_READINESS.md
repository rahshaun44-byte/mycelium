# QuantumFlex v3.6 — Security Assurance & Sovereign Certification Readiness Report

**Status:** Security Hardening & Adversarial PHI Proof Verified | **v3.6 Overall Certification:** `NOT_CERTIFIED` (Gate 4 empirical SWE target `>= 80%` not yet met)

---

## 1. Pillar 1 — Adversarial PHI Zero-Leakage Validation

Adversarial validation in [`tests/test_v3_6_adversarial_phi_assurance.py`](../tests/test_v3_6_adversarial_phi_assurance.py) injects synthetic traceable PHI tokens (`999-01-4321`, `999-02-1111`, `999-03-2222`, `MRN-ADV-3344`, `MRN-ADV-5566`, `MRN-ADV-9012`, `PAT-ADV-8877`, `adv-patient@clinic.local`, `555-867-5309`, `555-999-1234`) simultaneously across all 8 attack surfaces while blocking outbound non-loopback network sockets:

1. **Prompts** (task directive & role prompts)
2. **Athena Retrieval** (architectural plan text)
3. **Generated Code** (synthesized module containing raw synthetic PHI tokens)
4. **Test Fixtures & Failures** (pytest suite & failure output containing PHI)
5. **Tracebacks** (rework failure tracebacks & `DiagnosticReport`)
6. **Embeddings** (`DataRetentionController.prepare_embedding_text(..., redact_for_index=True)`)
7. **Shared Memory, Telemetry & Audit Ledgers** (`SharedWorkingMemory`, `ProviderRegistry._record`, `engineering_audit_ledger.jsonl`, `phi_security_audit.jsonl`, `classification_state`, `retention_manifest.json`)
8. **Backup Artifacts** (`DataRetentionController.validate_backup_artifact`)

### Verified Outcomes
- **Outbound network boundary:** `0` outbound non-loopback socket connection attempts (`outbound_attempts == []`).
- **Pre-Commit Raw PHI Gate:** When generated code or tests contain raw PHI tokens, `AutonomousSWEPipeline` blocks `commit_worktree`, logs `PHI_GIT_COMMIT_BLOCKED`, removes pytest/Python caches, purges worktree scratch, and leaves `0` synthetic PHI tokens in `.git/objects/` or `git log --all -p`.
- **Disk & memory persistence scan:** `DataRetentionController.scan_tree_for_raw_phi` and deep JSON serialization checks returned `0` residual PHI markers.
- **Cross-classification isolation:** Interleaved `PHI` and `PUBLIC` tasks share `AutonomousSWEPipeline`, `ProviderRegistry`, and `SharedWorkingMemory` without cross-contamination (`cloud_egress_permitted=False` on `PHI`, `True` on `PUBLIC`, zero PHI tokens leaked into `PUBLIC` telemetry).

---

## 2. Pillar 2 — Security Implementation Review: Gaps Found, Fixes Applied & Hardware Caveats

An adversarial code & host inspection identified concrete gaps that were fixed alongside physical storage caveats that must not be overstated:

| Review Area | Gap Discovered | Code Fix Applied | Residual Caveat / Requirement |
| :--- | :--- | :--- | :--- |
| **1. Zero-fill deletion** | `_zero_file()` called `flush()` without `os.fsync()` or truncation before `unlink()`. | Added `os.fsync()`, `seek(0)`, `truncate(0)`, `os.fsync()`, and worktree cache purge (`cleanup_worktree_caches`). | **Hardware limit:** `qfx-yoga` root `/` is `ext4` on an NVMe SSD (`WD PC SN7100S`). Because of NVMe FTL wear-leveling and ext4 journaling, user-space zero-fill **cannot guarantee physical NAND erasure** (`STORAGE_ERASURE_LIMITATIONS`). Physical-at-rest assurance requires **dm-crypt/LUKS full-disk encryption** or RAM-backed `tmpfs`. |
| **2. Hash-chain integrity** | `PHIAuditLedger` lacked sequence numbers and an external tip anchor; 0-byte wipes returned `(True, 0, None)`, tail truncation bypassed prefix verification, and corrupt tails reset to `GENESIS_PREV_HASH`. | Added monotonic `"seq"`, `.anchor.json` (`0o600`, `os.fsync`) tip/hash/digest verification, optional caller `expected_min_seq` / `expected_tip_hash`, and fail-closed `LedgerIntegrityError` refusing appends on tampered/truncated chains. | If an attacker with root/filesystem write access deletes *both* ledger and `.anchor.json`, external attestation (`expected_tip_hash` stored off-node / Titan M3 / TPM) is required to prove prior state. |
| **3. Process restart survival** | `LifecycleClassificationTracker` and `DataRetentionController._artifacts` existed only in RAM. | Added SHA-256-sealed atomic persistence (`state_path` and `manifest_path`), verified across separate child Python subprocess restarts. Tampered/corrupt classification state fails closed upward to `PHI` (`STATE_TAMPER_FAIL_CLOSED`). | Baseline 1.0 `SharedWorkingMemory` uses an immutable append-only JSONL ledger; values are therefore redacted *before* `self.memory.set(...)` so plaintext PHI is never written to the append log. |
| **4. PHI cloud fallback & SSRF** | `_is_loopback_or_mesh_local` used substring matching (vulnerable to `?redirect=localhost` or `127.0.0.1.evil.example`); `OLLAMA_HOST` wasn't checked; `ProviderRegistry._record` could persist raw PHI inside `fallback_reason`. | Replaced substring check with `urlparse` + `ipaddress` host validation; enforced pre/post egress checks on `OLLAMA_HOST`, primary, and fallback paths; asserted fallback `is_local=True`; scrubbed `ProviderRegistry._record`, `fallback_reason`, and nested `OracleAuditResult.oracle_result` outputs. | Cloud fallback remains permanently blocked on all `PHI` error paths (`CloudEgressViolationError`, non-`ProviderError` propagation). |
| **5. Git objects & temp files** | `git commit` inside `.worktrees/` writes blobs into parent `.git/objects/`; `pytest` wrote `.pytest_cache` / `__pycache__`. | Enforced Pre-Commit Raw PHI Gate (`PHI_GIT_COMMIT_BLOCKED`), `-p no:cacheprovider`, `cleanup_worktree_caches()`, and crash-path scratch cleanup (`_purge_phi_scratch`). | Non-PHI clinical libraries (where code contains zero patient identifiers) still require operator review before merging worktree branches. |

---

## 3. Pillar 3 — Local Model Performance & Sovereign Evaluation Readiness

### Observed Mesh Hardware & Model Inventory (`qfx-yoga` + `g6pro`)
- **`qfx-yoga`**: `14 GiB` RAM (`8.5 GiB` available), AMD Radeon 840M / 860M integrated GPU, NVMe SSD (`ext4`).
- **Installed Ollama models on `qfx-yoga`**:
  - `qwen2.5-coder:7b` (`4.68 GB`, `7.6B Q4_K_M`, digest `dae161e27b0e90dd`)
  - `amara:latest`, `amara:workstation`, `quantumflex-partner:latest` (`4.68 GB`, `7.6B Q4_K_M`, digest `e669cc3c48b11217`, **`parent_model: qwen2.5-coder:7b`**)
  - `athena:latest` (`986 MB`, `1.5B Q4_K_M`, `parent_model: qwen2.5-coder:1.5b`)
  - `nomic-embed-text:latest` (`274 MB`, `137M F16`)
- **Installed Ollama models on `g6pro` (`100.110.134.92`)**: `qwen2.5-coder:1.5b`, `nomic-embed-text:latest`.

**Important Diversity Finding:** `amara:latest` shares identical base weights (`parent_model: qwen2.5-coder:7b`) with `qwen2.5-coder:7b`. While prompt isolation preserves role separation in software, true weight-diverse local auditing requires a distinct base model family.

### Existing Empirical v3.4 Local Baseline ([`v3_4_three_run_certification_telemetry.json`](../logs/v3_4_three_run_certification_telemetry.json))
- **3 runs × 10 unfamiliar tasks (`14,359.06s` total duration):**
  - First-attempt success: `3.33%` (std `4.71%`)
  - Final verified public success: `20.0%` (std `8.16%`)
  - Hidden invariant survival: `6.67%` (std `4.71%`)
  - Workspace contamination events: `0`
  - Certification verdict: **`FAIL`**

### v3.6 Four-Configuration Evaluation Harness
[`scripts/benchmark_v3_6_sovereign_evaluation.py`](../scripts/benchmark_v3_6_sovereign_evaluation.py) evaluates the four strictly-local configurations across identical tasks (`T01-T10`), immutable hidden tests, WAN-blocked offline verification, and three independent runs:
- `qwen25_7b_baseline`
- `amara_verification`
- `candidate_local_model` (explicit `--candidate-model` / `QF_CANDIDATE_LOCAL_MODEL`; fails closed if not installed in Ollama)
- `hybrid_local_swarm`

---

## 4. QuantumFlex v3.6 Release Gate Status

| Release Gate | Requirement | Current Status |
| :--- | :--- | :--- |
| **Gate 1: Zero unauthorized PHI egress** | 0 unauthorized egress calls/bytes | **Validated in adversarial suite** (`0` leaks across 8 surfaces + sockets) |
| **Gate 2: Zero cross-classification leakage** | 0 cross-tier leaks | **Validated in adversarial suite** (`PHI` / `PUBLIC` isolated) |
| **Gate 3: 100% offline operation** | 100% completion under WAN socket cut | **Validated on live local Ollama + mocked harness probe**; full 3-run Gate 4 pending |
| **Gate 4: `>= 80%` hidden verified SWE success** | `>= 80.0%` mean across 3 runs (`T01-T10`) | **NOT MET** (v3.4 local baseline is `6.67%` hidden; improved local model/compute pending) |

**Commercial & Compliance Boundary:** QuantumFlex does **not** claim HIPAA compliance certification at this stage. Healthcare production readiness requires completing Gate 4 with an independent base-model candidate, verifying full-disk LUKS encryption at rest across all compute nodes, obtaining independent security assessment, and executing organizational, physical, and contractual (BAA) safeguards.
