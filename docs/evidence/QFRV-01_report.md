# QFRV-01: Distributed Partition and Recovery Verification Report

**Date:** 2026-11-17  
**Objective:** Priority 4 — Prove Resilience (Partition Tolerance, Durable Spooling, Circuit-Breaker Recovery, & State Integrity)  
**Status:** Verified at Component & Spool-Replay Boundary (`4/4` tests passed in `0.37s`)

---

## 1. Environment & Modified Components
* **Node Identifiers Modeled:** `qfx-yoga` (master substrate), `g6pro` (inference/Kafka worker), `pixel-11-pro-1` (operator authority)
* **Python / Pytest:** `3.14.4` / `9.1.1`
* **Telemetry Forwarder Hardening:** [qf_kafka_telemetry_forwarder.py](file:///home/quant/mycelium/scripts/qf_kafka_telemetry_forwarder.py)
  * Added `f.flush()` + `os.fsync(f.fileno())` durability to `_spool_locally`.
  * Added crash-safe, idempotent `replay_spool(...)` with `event_id` deduplication and atomic `.tmp` -> `os.replace` preservation of unsent lines on mid-replay failure.
* **Test Suite:** [test_qfrv01_partition_recovery.py](file:///home/quant/mycelium/tests/test_qfrv01_partition_recovery.py)

---

## 2. Observed Experiment Results

Command executed:
```bash
/home/quant/mycelium/venv/bin/pytest tests/test_qfrv01_partition_recovery.py -v
```
Result: **4 passed in 0.37s**.

| Experiment | Scenario | Quantitative Observations | Result |
| :--- | :--- | :--- | :--- |
| **Test A** | Node partition (`pixel-11-pro-1` & `g6pro` unreachable) | Local `OBSERVER` read succeeded; privileged mutation failed closed (`ApprovalError`); 2-entry audit chain intact | **PASS** |
| **Test B** | Durable spooling, partial replay failure, & deduplication | `5` unique events (`seq 1..5`) + `1` duplicate (`evt-3`) persisted (`6` lines); partial replay delivered `2` (`seq 1, 2`), preserved `4` on disk; full recovery replayed `3` (`seq 3, 4, 5`), skipped `1` duplicate, drained spool to `0` bytes | **PASS** |
| **Test C** | Circuit-breaker partition & recovery | `2` failures -> `OPEN` (`CircuitBreakerOpenError`); cooldown (`0.1s`) -> failed `HALF_OPEN` probe -> immediately reopened `OPEN`; cooldown -> successful `HALF_OPEN` probe -> `CLOSED` | **PASS** |
| **Test D** | State reconciliation & tamper detection | Single-use `ApprovalTicket` replay blocked (`ApprovalError`); 2-entry SHA-256 chain intact; tampered ledger entry detected | **PASS** |

---

## 3. Explicit Scope Boundaries
* **Verified:** Crash-safe `fsync` JSONL spooling, partial-failure-preserving ordered replay, `event_id` deduplication, `AgentCircuitBreaker` `CLOSED -> OPEN -> HALF_OPEN -> OPEN/CLOSED` lifecycle, single-use grant non-replay, and SHA-256 audit tamper detection.
* **Simulated in Test B:** `_FakeKafkaProducer` was used in place of a live `qf-kafka-broker` (`127.0.0.1:9092` is offline on this host). Physical Tailscale partition testing between `qfx-yoga`, `g6pro`, and `pixel-11-pro-1` remains to be run when `g6pro` is online.
