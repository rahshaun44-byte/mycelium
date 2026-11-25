# Signed-envelope persistence: integrity review and rollout (2026-11-24)

Design: `docs/design/SIGNED_ENVELOPE_PERSISTENCE.md`. Migration: `scripts/sql/010_telemetry_envelopes.sql`.

## Integrity review (the design's six items)

| # | Check | Result |
|---|---|---|
| 1 | Not in the QF-PRODUCTION-01 seal or provenance manifest | Confirmed: neither the tables nor `api_node/kafka_consumer.py` is listed. No ceremony needed. |
| 2 | `qf_reject_ledger_mutation()` covers the new tables, tested on scratch | UPDATE and DELETE rejected on both tables (scratch restore with owners, then production) |
| 3 | SECURITY DEFINER trigger: fixed `search_path`, no dynamic SQL | `SET search_path = public, pg_temp`; static SQL only; EXECUTE revoked from PUBLIC |
| 4 | Storage growth and retention | About 1 KB per pulse, about 5.6k pulses a day: roughly 6 MB a day, 2 GB a year. Decision: no retention now; revisit at 1 GB. |
| 5 | Kafka retention before promising a backfill | Topic still holds offset 0 (2026-11-21), so every signed pulse ever sent was available |
| 6 | Backup, copy first, then production | `~/qf-private/db-backups/telemetry-pre-010-*.dump`; rehearsed on `qf_mig010_test`, then applied |

## Behaviour verified

- As `qf_writer`: a first insert is stored; an identical replay inserts 0 rows; a different envelope
  with the same event_id inserts 0 rows, records a conflict row and raises `[QF-ENVELOPE-CONFLICT]`.
- `qf_writer` cannot read; a malformed signature fails the CHECK; `qf_verifier` can read.
- Consumer (`QF_STORE_ENVELOPES=1`, drop-in `80-store-envelopes.conf`): envelope and row in one
  transaction; a failure rolls both back and the offset is retried; a conflict logs `[SECURITY]`.
- A stored envelope read back from Postgres re-verifies against the pinned key; a tampered copy fails.

## Backfill

`scripts/qf_backfill_envelopes.py --apply`: full topic scan through offset 12473, 7,308 envelopes
re-verified (2 bad signatures skipped), 7,298 inserted as `kafka_backfill`, 0 conflicts.
Cross-check with migration 009: every row 009 proved by a signed envelope now has its envelope stored.

## Repair job (G1/G4), built and used the same night

`scripts/qf_anchor_repair.py`: a consumer-stored envelope with no anchor after 10 minutes is a gap.
Its first live use: pulse `2692fb99…` had been stored at 02:41:19 UTC, when a consumer restart
killed the process between the insert and the ledger hand-off (the G1 window the design
predicted). Re-verified and re-submitted: `anchored`, root `fd3830465aa8f2a4…`, 0 gaps left.
The 1,068 backfilled envelopes that predate the first anchor (2026-11-23 15:03 UTC) are history,
not gaps, and are deliberately not anchored late. `qf-alert-watch` sends a Telegram alert for any gap.

Still open by design: an engine `PROOF|<event_id>` verb would let a `duplicate` result recover the
real root (G4). Until then a duplicate is reported, never filled with an invented root.
