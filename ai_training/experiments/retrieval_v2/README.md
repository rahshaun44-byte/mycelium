# Experiment: Athena retrieval v2 (parked 2026-11-24)

Written by the Antigravity session, live in `athena-node` 19:14–19:58 EST, then **removed from
production** after `promotion_gate.py` rejected it (refusal accuracy 0.35 -> 0.20; see
`ai_training/model_reports/promotion_verdict_retrieval_v2_2026-11-24.json`).

| File | What |
|---|---|
| `athena_vector_db.v2.patch` | search change against `a064814` (stopwords, filters, evidence boosts) |
| `test_athena_retrieval_v2.py` | its tests (moved out of `tests/`; they target v2 only) |
| `~/qf-private/experiments/retrieval_v2/` | full copies plus the `mcp_layer/athena_api.py` patch (private code, not in git) |

The API patch and the search patch go together: the API passes `source=`, `date=` and other
new arguments to `similarity_search`. The API's refusal cutoff (0.35) never fires, because every
benchmark score is at least 0.42.

## What is worth keeping

- Stopword pruning for the lexical query: plausible cause of the +4.4-point hit@1 (paired 10/4, p = 0.18).
- Metadata filters (source, date, event_id): useful when the caller knows them.

## What must change before any boost returns (correction provenance)

The 2.2x boost keyed on `metadata.kind == "correction"`, which **the ingesting caller sets**.
Anyone with the ingest key could make their text outrank everything.

1. Corrections live in a trusted registry, not in self-declared metadata: an append-only
   AMARA table (same pattern as `telemetry_kem_annotations`, migration 009) holding the
   correction text's sha256, the owner who approved it, and the evidence it rests on.
2. The boost applies only when the chunk's content hash is in that registry.
3. The ingest API strips `kind`, `signed`, `verified` and `epistemic_tier` from caller metadata.
4. Tests: a caller-tagged "correction" gets no boost; a registry-backed one does; changing
   one byte of a registered correction removes the boost.
5. Re-run `eval_retrieval_v2.py` and the grounding check, then `promotion_gate.py`.

## Done 2026-11-24 (steps 1-3)

- Registry: `athena_correction_registry` (migration 011, append-only, owner-added rows). The KEM
  notice is registered by the sha256 of its exact text (`4945ebcc…`).
- `/ingest` strips `kind`, `evidence_type`, `signed`, `signature`, `verified`,
  `runtime_kem_verified`, `epistemic_tier` and `status=VERIFIED` (live in athena-node).
- `src/athena_corrections.is_registered_correction()` is the only test a future boost may use;
  it fails closed. Steps 4–5 (boost tests, re-benchmark) wait until a boost is proposed again.
