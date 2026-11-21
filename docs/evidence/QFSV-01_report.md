# QFSV-01: QuantumFlex Hardware Identity Verification Report

**Date:** 2026-11-17  
**Objective:** Priority 2 — Prove Security (Sub-deliverable 1: Hardware Identity Boundary)  
**Status:** Verified at Software/Key-Pinning Boundary (`device_auth.py` + enrolled `pixel-11-pro.pem`)

---

## 1. Software & Key Artifacts
* **Python:** `3.14.4` (`/home/quant/.venv/bin/python3`)
* **Pytest:** `9.1.1`
* **Verification Module:** [device_auth.py](file:///home/quant/mycelium/mcp_layer/qf_bot/device_auth.py)
* **Enrolled Device Key:** `~/.config/quantumflex/devices/pixel-11-pro.pem` (`qfx-pixel.pem` symlink)
* **Test Suite:** [test_qfsv01_hardware_identity.py](file:///home/quant/mycelium/tests/test_qfsv01_hardware_identity.py)

---

## 2. Observed Test Results
Command executed:
```bash
/home/quant/mycelium/venv/bin/pytest tests/test_qfsv01_hardware_identity.py -v
```
Result: **5 passed in 0.05s**.

| # | Check | Observed Result |
| :--- | :--- | :--- |
| 1 | Real `pixel-11-pro.pem` & `qfx-pixel.pem` on disk load as `SECP256R1` (NIST P-256) | **PASS** |
| 2 | Valid ECDSA P-256 / SHA-256 canonical request signature authenticates & consumes nonce | **PASS** |
| 3 | Replay of identical signed request (same nonce) is rejected (`None`) | **PASS** |
| 4 | Tampered body, path, or signature is rejected without burning the valid nonce | **PASS** |
| 5 | Timestamp outside `±60s` skew window or malformed nonce fails closed | **PASS** |
| 6 | Unregistered device ID, path-traversal ID (`../`), and missing headers fail closed | **PASS** |

---

## 3. Explicit Scope Boundaries
* **Verified:** Pinned key loading from `~/.config/quantumflex/devices/`, canonical `QF1` ECDSA P-256/SHA-256 verification, SQLite WAL single-use nonce consumption, and fail-closed rejection of invalid/unregistered callers.
* **Not yet exercised in this run:** Live end-to-end signing round-trip from the physical Pixel 11 Pro Titan M3 StrongBox over ADB/Tailscale HTTPS.
