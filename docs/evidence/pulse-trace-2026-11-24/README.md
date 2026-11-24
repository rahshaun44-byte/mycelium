# End-to-end trace of one telemetry pulse (2026-11-24, read-only)

**Pulse:** `event_id d400f40c-4890-480f-a0c7-fcde839c6956`, signed at 2026-11-24 15:17:54 EST.

Every step was read-only: no replay into production, no rewind of the live group, no ledger writes. The probes use manual partition assignment with `group_id=None` and never commit.

| Step | Evidence |
|---|---|
| **Origin** | `qf-kafka-telemetry` on qfx-yoga, seq 1549. Signs with `QF_TELEMETRY_SIGNING_KEY` (`key_id=qfx-yoga-telemetry-v1`). |
| **Kafka** | Stored **twice**, at offsets **10970** and **10971**. The two copies are byte-identical with the same producer timestamp. Cause: `request_timeout_ms=1500` expired while the broker was acknowledging, so the client retried a write that had already succeeded. The last 600 offsets hold 4 such duplicates (~0.7%). |
| **Signature** | The consumer's own `verify_envelope()` accepts both copies against the pinned key. A one-character tampered copy raises `TelemetrySignatureError` (`verify_trace.py`). |
| **Key** | The pinned public key (sha256 `8109eebb…`) is derived from the producer's private key: in-memory check, result MATCH. Key generated 2026-11-23 05:25:56, pinned in `60-telemetry-signing.conf` 05:29:01, together with `QF_TELEMETRY_REQUIRE_SIGNED=1`. The pulse was signed about 34 h later, while the pin was in force. |
| **Consumer** | Same process (pid 380089, up since 13:08) logged `[INGESTED]` at 15:17:56.121, then `[REPLAY] … skipping` 59 ms later for the second copy. |
| **PostgreSQL** | `telemetry_log`: exactly 1 row (`PULSE_OK`). `ledger_anchors`: exactly 1 row, state root `28645720db74…`. |
| **Offset** | The live group's committed offset is 11027 (lag 0) at 15:31:59, past both copies. The process did not restart in between, and it commits after every stored or replay-skipped pulse. |

## Findings
1. **Producer duplicates (~0.7%).** Proposed fix: `enable_idempotence=True` and a longer `request_timeout_ms`. It needs `IdempotentWrite` on the broker ACL. Not applied; a reviewed change is required.
2. **Key custody.** The signing key is a 0600 file on the same host and user as the producer. It is not hardware-backed and there is no revocation list. A same-user compromise could sign pulses.
3. **Dedupe works as designed.** The duplicate was absorbed at the AMARA insert, so Athena and the ledger saw it once.
