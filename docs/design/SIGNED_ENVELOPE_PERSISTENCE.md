# Design: persist signed telemetry envelopes (anchor repair and content binding)

Status: **APPLIED 2026-11-24** as migration 010 (tables, consumer write, backfill). Integrity review and evidence: `docs/evidence/envelope-persistence-2026-11-24/`. The repair job (G1/G4) is not built yet.
Date: 2026-11-24. Context: `docs/evidence/pulse-trace-2026-11-24/`, `docs/evidence/QF-PRODUCTION-01_DRIFT_2026-11-24/`.

## 1. Problems

| # | Gap | Evidence |
|---|---|---|
| G1 | A pulse can be stored in AMARA but never anchored. This happens if the consumer dies between the `telemetry_log` insert and the ledger bridge. A replay is then skipped by the `event_id` conflict guard, so nothing re-anchors it. | Code order in `api_node/kafka_consumer.py`. Never observed: 0 of 4066 stored pulses lack an anchor (2026-11-24). |
| G2 | The signed envelope is not kept. `telemetry_log` stores readings only, and the engine needs `event_id`, the canonical JSON and the signature (`TELEMETRY|<signed>|<sig>`). So a repair job cannot rebuild a valid submission from the database. | `src/telemetry_signing.py` header; schema of `telemetry_log`. |
| G3 | The same `event_id` with different signed content is dropped silently as a "replay". | The conflict guard compares `event_id` only. |
| G4 | `anchored_unrecorded`: the engine accepted the event, but the root was not written to `ledger_anchors`. A re-submit returns `duplicate`, and the engine does not return the original root. | `src/ledger_bridge.py::_try`; `EvidenceEngine::register_evidence` is write-once. |

## 2. Facts the design relies on (verified 2026-11-24)

- `telemetry_log` has 70,765 rows and is 13 MB. The trigger `trg_immutable_telemetry_log` rejects UPDATE, DELETE and TRUNCATE. `event_id` is UNIQUE.
- `ledger_anchors`: `event_id` is the PK. `qf_writer` may only INSERT. SELECT is granted to `qf_verifier`, `athena_reader` and `amara_dashboard_service`.
- The engine is write-once per `evidence_id` and throws on a repeat. The bridge maps a repeat to `duplicate`, so re-submitting can never double-anchor.
- The envelope is `{v, key_id, event_id, signed, sig}`, about 1 KB. At 5,760 pulses a day that is roughly 6 MB a day, or about 2 GB a year.

## 3. Proposal

**Do not alter `telemetry_log`.** Leave its history and trigger untouched. Add one new append-only table:

```sql
-- scripts/sql/009_telemetry_envelopes.sql  (PROPOSED, NOT APPLIED)
CREATE TABLE public.telemetry_envelopes (
    event_id         text PRIMARY KEY,
    key_id           text NOT NULL,
    signed           text NOT NULL,          -- "<event_id>|<canonical JSON>"
    sig              text NOT NULL CHECK (sig ~ '^[0-9a-f]{128}$'),
    envelope_sha256  text NOT NULL CHECK (envelope_sha256 ~ '^[0-9a-f]{64}$'),
    stored_at        timestamptz NOT NULL DEFAULT now()
);
-- same immutability trigger as telemetry_log / ledger_anchors
CREATE TRIGGER trg_immutable_telemetry_envelopes BEFORE DELETE OR UPDATE OR TRUNCATE
  ON public.telemetry_envelopes FOR EACH STATEMENT EXECUTE FUNCTION qf_reject_ledger_mutation();
REVOKE ALL ON public.telemetry_envelopes FROM PUBLIC;
GRANT INSERT ON public.telemetry_envelopes TO qf_writer;
GRANT SELECT ON public.telemetry_envelopes TO qf_verifier;
```

**Consumer (G2):** insert the envelope and the `telemetry_log` row **in the same transaction**, so a stored pulse always has its envelope.

**Content binding (G3):** a `BEFORE INSERT` trigger (SECURITY DEFINER, owner `amara_admin`) on `telemetry_envelopes` checks for an existing row with the same `event_id` and a **different** `envelope_sha256`. If one exists, it writes a row to `telemetry_envelope_conflicts` and raises, so the consumer logs `[SECURITY]` rather than `[REPLAY]`. `qf_writer` stays INSERT-only. Identical re-delivery still hits `ON CONFLICT DO NOTHING` as today.

**Repair job (G1, G4)**, `scripts/qf_anchor_repair.py`, run by a user timer:
1. Connect as `qf_verifier` (read). Select `telemetry_envelopes` rows that have no `ledger_anchors` row.
2. Re-verify each envelope with the pinned key (`verify_envelope`). If it fails, record it and skip.
3. Re-submit through `LedgerBridge`:
   - `anchored` → the bridge records the root as `qf_writer`.
   - `duplicate` (G4) → the engine already holds it. Record it in `ledger_anchor_gaps` with reason `engine_holds_root_unknown`. Do not invent a root. Closing G4 for real needs an engine `PROOF|<event_id>` (or similar) IPC verb, which is out of scope here.
4. The job is idempotent and safe to re-run. If it crashes, the next run continues from the database state, so the recovery itself is recoverable.

**Backfill (history):** the 70,765 older rows have no stored envelope. Kafka holds the original envelopes only for its retention window. A one-time backfill can read the topic, re-verify every signature, and insert envelopes for matching `event_id`s. Rows older than retention stay envelope-less, and that is recorded rather than faked.

## 4. Alternatives rejected

| Option | Why not |
|---|---|
| Add columns to `telemetry_log` | `ALTER` on the immutable table changes a sealed audit structure, and old rows would hold NULLs that look like data. |
| Give `qf_writer` SELECT | Weakens the least-privilege design. The repair job does not need it. |
| Replay only from Kafka | Retention-bound, so the audit trail would depend on broker configuration. |

## 5. Tests required before rollout

1. Envelope and log row are atomic: inject a failure after the log insert and assert neither row exists.
2. Identical re-delivery: still one row in each table, logged `[REPLAY]`.
3. Same `event_id`, different content: a conflict row and a `[SECURITY]` log, and the original row is unchanged.
4. Repair, engine missing the event: anchored exactly once.
5. Repair, engine already holds it: a `ledger_anchor_gaps` row and no fake root.
6. Repair crash halfway, then re-run: no duplicates, and the run finishes.
7. A backfilled envelope must pass `verify_envelope` before insert. A tampered envelope is rejected.

## 6. Integrity review (must be signed off before 009 runs)

- [ ] Confirm `telemetry_envelopes` is not in the QF-PRODUCTION-01 seal or the provenance manifest. If it should be, plan a ceremony.
- [ ] Confirm `qf_reject_ledger_mutation()` covers the new table and test the trigger on a scratch database.
- [ ] Review the SECURITY DEFINER trigger: fixed `search_path` and no dynamic SQL.
- [ ] Measure storage growth and decide retention, or explicitly decide on none.
- [ ] Check Kafka topic retention before promising any backfill window.
- [ ] Back up the `amara-matrix` volume, apply on a copy first, then production.
