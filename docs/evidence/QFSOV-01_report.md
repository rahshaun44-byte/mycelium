# QFSOV-01: Zero-WAN Sovereignty Verification Report

**Date:** 2026-11-17  
**Objective:** Priority 3 — Prove Sovereignty (WAN-Independent Local Operation)  
**Status:** Verified at Single-Node Loopback Boundary (Live Ollama + Athena + Postgres + OPA + Podman + SQLite + JSONL Spooling)

---

## 1. Hardware & Software Environment
* **OS / Kernel:** Linux `7.0.0-43-generic` (`x86_64`)
* **Python / Pytest:** `3.14.4` / `9.1.1`
* **Local Models Verified in Ollama (`127.0.0.1:11434`):** `athena:latest` (`986 MB`), `amara:latest` (`4.7 GB`), `nomic-embed-text:latest` (`274 MB`), `qwen2.5-coder:1.5b` (`986 MB`), `qwen2.5-coder:7b` (`4.7 GB`)
* **Live Loopback Services Exercised:**
  * Ollama (`127.0.0.1:11434`)
  * Athena FastAPI (`127.0.0.1:8001`)
  * PostgreSQL (`127.0.0.1:5432`)
  * OPA (`0.68.0`, `127.0.0.1:<port>`, [qsef_execution.rego](file:///home/quant/mycelium/sentinel/policies/qsef_execution.rego))
  * Rootless Podman (`5.7.0`, `--network=none`)
* **Test Suite:** [test_qfsov01_zero_wan.py](file:///home/quant/mycelium/tests/test_qfsov01_zero_wan.py)

---

## 2. Controlled Experiment Results

Command executed:
```bash
/home/quant/mycelium/venv/bin/pytest tests/test_qfsov01_zero_wan.py -v
```
Result: **5 passed in 0.47s**.

| # | Scenario | Isolation Mechanism | Observed Result |
| :--- | :--- | :--- | :--- |
| 1 | Complete WAN isolation | Python `socket.connect` / `connect_ex` blocked on all non-loopback IPs (`WAN_BLOCKED`) + Podman `--network=none` | **PASS** (`1.1.1.1:443` & `1.1.1.1:80` denied; loopback operational) |
| 2 | Local AI inference under WAN block | Live `127.0.0.1:8001/health` + `127.0.0.1:11434/api/generate` (`athena:latest`, `num_ctx=2048`, `num_predict=16`) | **PASS** (non-empty local inference completed with zero WAN) |
| 3 | Authorization without cloud dependencies | Live OPA `0.68.0` + `PolicyEngine.authorize` under WAN block | **PASS** (`OBSERVER` read `PERMITTED`, `OBSERVER` mutation `DENIED`) |
| 4 | Local messaging, persistence & audit | `qf_kafka_telemetry_forwarder._spool_locally` JSONL, SQLite write/read, Postgres `127.0.0.1:5432` TCP check, `AuditLogger` | **PASS** (all local stores persisted; 1-entry SHA-256 chain verified) |
| 5 | Recovery after WAN restoration | Re-enabled non-loopback sockets; checked `8001/health`, `11434/api/tags`, and `PolicyEngine` | **PASS** (services healthy, zero state corruption) |

---

## 3. Explicit Scope Boundaries & Distinctions
* **WAN-Independent (Proven on `qfx-yoga`):** Essential local inference, OPA policy authorization, SQLite/Postgres persistence, Podman isolation, and audit logging operate with all non-loopback sockets blocked.
* **Not yet exercised in QFSOV-01:**
  * Live `qf-kafka-broker` (`127.0.0.1:9092` is currently offline, so telemetry exercised the local JSONL spool fallback).
  * Multi-node mesh partition & recovery across `qfx-yoga` ↔ `g6pro` ↔ `pixel-11-pro-1` (belongs to **Priority 4 — Prove Resilience**).
