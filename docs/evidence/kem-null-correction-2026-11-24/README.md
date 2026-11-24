# KEM NULL correction (2026-11-24)

**Bug:** until ~18:36 EST the Kafka consumer read `active_kem`, a key the forwarder no longer
sends (it sends `configured_kem`, `runtime_kem`, `runtime_kem_verified`). Every AMARA note and
Athena narrative recorded "KEM NULL". Fixed in `48ae5fa`.

**History was not rewritten.** `telemetry_log` is append-only and was not modified. Migration
`scripts/sql/009_telemetry_kem_annotations.sql` adds an append-only `telemetry_kem_annotations`
table and the view `telemetry_log_kem_annotated`.

**Ground truth:** read-only scan of the whole `qf-telemetry` topic (offset 0 to the end) with
every signed pulse re-verified. All 10,270 pulses carrying KEM fields said
`configured_kem=ML-KEM-768`, `runtime_kem_verified=false`. 2 bad-signature pulses were ignored.

| Basis | Rows |
|---|---|
| kafka_signed_envelope (signature re-verified, offset recorded) | 6,597 |
| kafka_unsigned_pulse (pre-signing, not cryptographically verified) | 517 |
| not_recoverable_no_event_id | 4,582 |
| **Total "KEM NULL" rows annotated** | **11,696** |

**Process (integrity review):**
1. Not in the seal or the provenance manifest.
2. Full `pg_dump` before any change (`~/qf-private/db-backups/telemetry-pre-009-*.dump`).
3. Rehearsed on a scratch restore. The first rehearsal caught a CRLF bug. A `--no-owner` restore
   gave a false view-permission failure, so it was redone with owners to match production. The
   first exploratory scan stopped early on a consumer timeout, so the backfill now refuses to
   write unless it reaches the end of the topic.
4. Fresh dump, applied to production in one transaction.
5. Verified: every NULL row annotated; UPDATE and DELETE rejected by `qf_reject_ledger_mutation`;
   `athena_reader` can read the view; live pipeline unaffected (lag 0).

**Athena:** its entries are a derived index with no `event_id`, so they cannot be matched to
pulses row by row. One correction notice was ingested (`source=qf-correction-notice`). It ranks
#1 for "telemetry KEM NULL correction" but not for a general KEM question. Athena's relevance
ranking across about 13k entries is a separate open issue.
