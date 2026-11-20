# QuantumFlex v3.5.1 — Sovereign Data Protection & Local Intelligence Enforcement

## Executive Summary

QuantumFlex v3.5.1 establishes sovereign, local-first AI execution as the architectural foundation while treating external cloud model providers (including Claude / Anthropic) strictly as optional, disabled-by-default capabilities for non-regulated (`PUBLIC` or explicitly authorized `INTERNAL`) workloads.

> **Regulatory Boundary Note:** Local-first execution, technical egress blocks, PHI redaction, and hash-chained audit logs provide technical security foundations for healthcare and regulated customers, **not legal HIPAA compliance certification by code alone**. Full HIPAA compliance requires the customer's organizational administrative safeguards, physical facility controls, risk analysis, operational policies, and contractual Business Associate Agreements (BAAs) where applicable.

---

## 1. Deployment Policy Matrix

| Data Classification | Model Execution | External Cloud Access | Cloud Fallback on Failure |
| :--- | :--- | :--- | :--- |
| **`PUBLIC`** | Local (`ollama`) or approved cloud | Optional (`QUANTUMFLEX_CLOUD_EGRESS=enabled`) | Permitted only when cloud opted in |
| **`INTERNAL`** | Local by default | Blocked unless explicitly authorized (`allow_internal_cloud=True` / `QUANTUMFLEX_ALLOW_INTERNAL_CLOUD=enabled` + cloud opt-in) | Permitted only when explicitly authorized |
| **`CONFIDENTIAL`** | Local only | Prohibited by default (`allow_confidential_cloud=False`) | Disabled by default |
| **`PHI` / `ePHI`** | Customer-controlled local compute only (`qfx-yoga`, `g6pro`) | **Strictly prohibited** (enforced at ingress, registry, and oracle boundaries; remote endpoints rejected even under local provider aliases) | **Always disabled** |

Fail-closed rule: invalid, unrecognized, or ambiguous classification labels (`parse_classification(..., fail_closed_to=DataClassification.PHI)`) and uncertainty indicators escalate upward—never downward. Environment overrides `QF_DEFAULT_CLASSIFICATION` and `QF_PHI_MODE=enabled` elevate the baseline floor globally for regulated deployments.

---

## 2. Five Security & Governance Components

Implemented in [`mcp_layer/security/data_classification_guard.py`](../mcp_layer/security/data_classification_guard.py) and enforced across [`mcp_layer/providers/provider_registry.py`](../mcp_layer/providers/provider_registry.py), [`mcp_layer/providers/oracle_auditor.py`](../mcp_layer/providers/oracle_auditor.py), [`mcp_layer/providers/base.py`](../mcp_layer/providers/base.py), and [`mcp_layer/autonomous_swe_pipeline.py`](../mcp_layer/autonomous_swe_pipeline.py):

1. **`DataClassificationGuard` & `LifecycleClassificationTracker`**
   - Classifies payloads across `PUBLIC < INTERNAL < CONFIDENTIAL < PHI` using deterministic rules (`_PHI_RULES`, `_UNCERTAIN_PHI_RULES`, `_CONFIDENTIAL_RULES`, `_INTERNAL_RULES`).
   - Enforces a **monotonic high-water mark**: once escalated (e.g., by an ingress prompt, RAG retrieval, generated code, fixture, or traceback), classification never regresses when later stages contain benign `PUBLIC` text.
   - Any programmatic or AI-suggested downgrade (`LifecycleClassificationTracker.attempt_downgrade` / `record_stage(..., raise_on_downgrade=True)`) raises `ClassificationDowngradeError`, increments `downgrade_attempts_blocked`, and logs a `DOWNGRADE_BLOCKED` security event.

2. **`EgressPolicyEnforcer`**
   - Evaluates outbound dispatches before invoking any provider in `ProviderRegistry._invoke_provider` and verifies `is_local` + endpoint locality (`127.0.0.1`, `localhost`, `qfx-yoga`, `g6pro`, customer LAN/Tailscale mesh).
   - Raises `CloudEgressViolationError` (subclass of `PermissionError` — non-retryable, fail-closed abort) whenever `PHI`, default-`CONFIDENTIAL`, unauthorized `INTERNAL`, or non-opted-in `PUBLIC` data targets external cloud inference or WAN endpoints.

3. **`LocalModelPolicy`**
   - Governs approved sovereign providers (`DEFAULT_APPROVED_LOCAL_PROVIDERS = ("ollama",)`), model families (`athena`, `amara`, `quantumflex-partner`, `qwen2.5-coder`, `qwen3-coder`, `devstral`, `nomic-embed-text`), and compute nodes.
   - **`qfx-yoga`** (primary 7B coding / Athena / verification node) and **`g6pro`** (secondary workstation / lightweight compute node) are approved for regulated & PHI compute.
   - **`qfx-pixel` / `pixel-11-pro`** (`DEFAULT_RESTRICTED_IDENTITY_ONLY_NODES`) are restricted to hardware identity, approval workflows, and telemetry oversight—and blocked via `LocalPolicyViolationError` from primary `PHI` / `CONFIDENTIAL` model inference.

4. **`PHIAuditLedger`**
   - Maintains a thread-safe, `os.fsync`-flushed, SHA-256 hash-chained JSONL ledger (`GENESIS_PREV_HASH = "0" * 64`, linking `prev_hash -> record_hash`, verified via `verify_chain_integrity()`).
   - Automatically scrubs PHI & secret tokens (`sanitize_phi_text` / `sanitize_phi_structure` replacing SSNs, MRNs, patient identifiers, DOBs, emails, phone numbers, ICD diagnoses, health plan IDs, and private keys with deterministic `[REDACTED-PHI:<sha256[:8]>]` tags) before writing audit records.

5. **`DataRetentionController`**
   - Tracks lifecycle artifacts (`worktree`, `shared_memory`, `embedding`, `backup`, `log`) with customer-configured per-tier TTLs (`DEFAULT_RETENTION_SECONDS`), preventing TTL extension or classification downgrades on re-registration.
   - Performs zero-fill overwrite (`_zero_file`) prior to recursive unlinking on expiry (`purge_expired`) or optional immediate completion purge (`purge_phi_scratch_on_completion=True`).
   - Enforces backup & embedding hygiene (`validate_backup_artifact` rejects remote cloud URIs `s3://`, `gs://`, `az://`, `http(s)://` and unredacted PHI plaintext; `prepare_embedding_text` propagates classification into `"embedding"` and scrubs PHI when indexing).

---

## 3. Full-Lifecycle Propagation Across 9 Surfaces

`AutonomousSWEPipeline.execute_task(..., data_classification=...)` attaches a single `LifecycleClassificationTracker` to every stage of a task:

1. **Ingress & Model Requests (`model_request`)** — `classification_context=tracker` passed to every `ProviderRegistry.generate_for_role` call (Architect, Developer, QA Generator, AST Guard Repair, Oracle Repair, Rework QA/Developer Repair, and OracleAuditor).
2. **Athena Retrieval (`athena_retrieval`)** — Monotonic classification inspection on retrieved architectural context (`plan_text`).
3. **Embeddings (`embedding`)** — `DataRetentionController.prepare_embedding_text(..., redact_for_index=(cls == DataClassification.PHI))` propagates classification and scrubs PHI before vector indexing.
4. **Shared Working Memory (`shared_memory`)** — Stores explicit `classification=tracker.classification.value` via `SharedWorkingMemory.set(...)` and sanitizes `plan` and `directive` before writing when classified `PHI`.
5. **Generated Code (`generated_code`)** — Inspects synthesized code after every Developer generation or rework repair iteration.
6. **Test Fixtures (`test_fixture`)** — Inspects generated and repaired pytest suites prior to AST Guard and OracleAuditor execution.
7. **Oracle Execution & Tracebacks (`oracle_execution`, `traceback`)** — `OracleAuditor.audit` propagates fixture/traceback classification monotonically and scrubs `summary`, `reasoning`, and `remediation_hint` for `PHI`; `AutonomousSWEPipeline` sanitizes failing stdout/stderr/rework prompts/`DiagnosticReport` snippets in `ReworkAttempt`.
8. **Git Commits & Audit Logs (`audit_log`, `engineering_audit_ledger.jsonl`)** — Sanitizes PHI in commit messages, abort summaries, `SWEPipelineReport.directive`, and Step 8 `audit_entry` (`sanitize_phi_structure`), recording `data_classification`, `cloud_egress_permitted`, and `downgrade_attempts_blocked` in `to_verification_contract()`.
9. **Backups & Scratch Retention (`backup`, `worktree`)** — Step 8 validates `audit_entry` via `DataRetentionController.validate_backup_artifact(...)`, and `retention_controller` enforces customer TTL expiry / zero-fill scratch deletion.

---

## 4. Verification & Frozen Baseline Guarantees

- Baseline 1.0 subsystems (`policy_engine.py`, `device_auth.py`, `approval_manager.py`, `audit_logger.py`, `shared_working_memory.py`, `athena_api.py`, `ast_guard.py`, `reference_oracle.py`, C++/Rust/OPA Rego/Solidity contracts) and v3.4 evaluation tags/evidence remain unmodified.
- Verification contract ownership remains strictly local (`verification_provider="local"`, deterministic `ASTGuard`, `ReferenceOracle`, and isolated `pytest`), regardless of how roles are configured for `PUBLIC` tasks.
- Covered by automated unit and end-to-end verification in [`tests/test_v3_5_1_data_classification_guard.py`](../tests/test_v3_5_1_data_classification_guard.py).
