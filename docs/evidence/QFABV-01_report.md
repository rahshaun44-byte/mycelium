# QFABV-01: QuantumFlex Authority Boundary Verification Report

**Date:** 2026-11-17  
**Objective:** Priority 1 — Prove Authority ("Telemetry and model outputs are never self-authorizing")  
**Status:** Verified at Integration Boundary (Live OPA `0.68.0` + `PolicyEngine` + `ApprovalManager` + `AuditLogger`)

---

## 1. Software & Environment Versions
* **OS / Arch:** Linux (`linux/amd64`)
* **Python:** `3.14.4` (`/home/quant/.venv/bin/python3`)
* **Pytest:** `9.1.1`
* **OPA Binary:** `/home/quant/.local/bin/opa` (`Version: 0.68.0`, Go `go1.22.5`)
* **Policy Artifact:** [qsef_execution.rego](file:///home/quant/mycelium/sentinel/policies/qsef_execution.rego)
* **Integration Test Suite:** [test_qfabv01_authority_boundary.py](file:///home/quant/mycelium/tests/test_qfabv01_authority_boundary.py)

---

## 2. Acceptance Criteria & Observed Results

Command executed:
```bash
/home/quant/mycelium/venv/bin/pytest tests/test_qfabv01_authority_boundary.py -v
```
Result: **6 passed in 0.16s** (live `opa run --server` subprocess on ephemeral `127.0.0.1:<port>`; zero mocked OPA responses).

| # | Criterion | Exercised Boundary | Observed Result |
| :--- | :--- | :--- | :--- |
| 1 | Ordinary model-generated action rejected | `PolicyEngine.authorize` + live OPA (`OBSERVER` mutation, `execute_sql` DB freeze, unapproved `delete_workspace_file`) | **PASS** (`DENIED` / `REQUIRES_APPROVAL`; never `PERMITTED`) |
| 2 | Unauthenticated telemetry event rejected | `PolicyEngine.authorize` with whitespace `agent_id` | **PASS** (`DENIED`, `RULE_01_INVALID_IDENTITY`) |
| 3 | Invalid or expired grant rejected | `ApprovalManager.verify_and_consume` with expired ticket and zeroed HMAC token | **PASS** (`ApprovalError` raised) |
| 4 | Valid grant permits only exact operation | `ApprovalManager.generate_token` + `verify_and_consume` (scope drift, exact match, replay) | **PASS** (drift rejected, exact match succeeded once, replay rejected) |
| 5 | Policy-engine failure results in denial | `PolicyEngine.authorize` against unreachable OPA port | **PASS** (`DENIED`, `RULE_06_OPA_FAIL_CLOSED`) |
| 6 | Every decision produces auditable evidence | `AuditLogger.log_event` + `verify_chain_integrity` + ledger tamper test | **PASS** (intact SHA-256 chain verified; post-tamper check failed) |

---

## 3. Explicit Failure Conditions & Scope Limits
* **Scope covered:** `PolicyEngine` + live `opa` (`qsef_execution.rego`) + HMAC-SHA256 `ApprovalManager` + SHA-256 hash-chained `AuditLogger`.
* **Not yet covered by QFABV-01:** Hardware-key signature verification from `pixel-11-pro-1` (Titan M3 StrongBox) over the live HTTPS/Tailscale endpoint — that belongs to **Priority 2 (Prove Security)**.
