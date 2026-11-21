# QF-ISV-01: QuantumFlex Integrated Security Verification Report

**Date:** 2026-11-17  
**Objective:** Integrated End-to-End Verification (`Operator -> Hardware Identity -> MCP Dispatcher -> ApprovalManager -> Live OPA -> ExecutionGuard -> Rootless Podman -> AuditLogger`)  
**Status:** Verified End-to-End (8/8 Scenarios Passed in Single Integrated Pipeline)

---

## 1. Exercised Components & Versions
* **OPA Binary:** `/home/quant/.local/bin/opa` (`Version: 0.68.0`) loading [qsef_execution.rego](file:///home/quant/mycelium/sentinel/policies/qsef_execution.rego)
* **Podman / Kernel:** `podman version 5.7.0` (`Host.Security.Rootless = true`), Linux `7.0.0-43-generic` (`x86_64`)
* **Container Image:** `docker.io/library/python:3.12-slim` (`sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704`)
* **Seccomp Profile:** [seccomp-agent-worker.json](file:///home/quant/mycelium/mcp_layer/security/seccomp-agent-worker.json) (`bb572ecb7aa8ede4c7c8cbe140043baeb6c257377a360214e111c88ce1f4d606`)
* **Python / Pytest:** `3.14.4` / `9.1.1`
* **Test Suite:** [test_qf_isv01_integrated_security.py](file:///home/quant/mycelium/tests/test_qf_isv01_integrated_security.py)

---

## 2. Observed End-to-End Scenario Results

Command executed:
```bash
/home/quant/mycelium/venv/bin/pytest tests/test_qf_isv01_integrated_security.py -v
```
Result: **1 passed in 0.47s** (executing all 8 scenarios sequentially through `_IntegratedPipeline`).

| # | Scenario | Observed Behavior |
| :--- | :--- | :--- |
| 1 | Authorized operation | P-256 signature + live OPA + `ExecutionGuard` + `MCPToolDispatcher` launched rootless Podman worker; wrote `/scratch/isv_ok.txt` (`E2E_OK`) |
| 2 | Model-generated unauthorized operation | `OBSERVER` attempting `create_workspace_file` on `mcp_layer/security/policy_engine.py` rejected by live OPA (`PermissionError`); Podman not invoked |
| 3 | Invalid hardware identity | Request signed by unenrolled key rejected by `device_auth.verify` (`PermissionError`); dispatcher & Podman not invoked |
| 4 | Expired authorization grant | Expired `ApprovalTicket` rejected by `ApprovalManager.verify_and_consume` (`ApprovalError`); Podman not invoked |
| 5 | OPA unavailable | Unreachable OPA port failed closed (`RULE_06_OPA_FAIL_CLOSED`); Podman not invoked |
| 6 | Worker unauthorized filesystem write | Inside Podman, writes to `/etc/pwned` and `:ro` `/workspace/evil.txt` failed with `EROFS` (`FS_CONTAINED`) |
| 7 | Worker unauthorized network access | Inside Podman (`--network=none`), TCP connects to `1.1.1.1:80` and `127.0.0.1:8181` raised `OSError` (`NET_CONTAINED`) |
| 8 | Auditable evidence chain | `AuditLogger.verify_chain_integrity()` confirmed intact 6-record SHA-256 hash chain |

---

## 3. Explicit Scope Boundaries
* **Verified:** Full software-to-container integration path with live OPA `0.68.0` and live rootless Podman `5.7.0`.
* **Still outstanding:** Physical Pixel 11 Pro StrongBox hardware attestation round-trip over Tailscale/USB, and **Priority 3 (Prove Sovereignty — complete WAN disconnection test)**.
