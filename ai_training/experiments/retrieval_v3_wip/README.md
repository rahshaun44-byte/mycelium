# Retrieval v3 WIP (parked 2026-11-25, not promoted)

An uncommitted change to `sentinel/intelligence/athena_vector_db.py` was found in the working
tree on 2026-11-25 (file mtime 10:45:48 EST; author session unknown). It was parked here and the
live file was reverted to `HEAD` (`5729a5f`).

- `athena_vector_db.worktree-2026-11-25.patch`: the diff against `HEAD`
  (sha256 `f592c1d74d7b7d280dd9c1cb6d54a7872a712785ef94ae3f906fa844ff4c4910`)
- `athena_vector_db.worktree-2026-11-25.py`: the full file as found
  (sha256 `1c1b13c8a1de1398d4895dada3897b9f4c01d2efd38d552a499b1d97ed00a6dc`)

## What it changed

Metadata filters (`source`, `date`, `event_id`, `evidence_type`), stopword-filtered FTS tokens
(LIMIT 50 → 120), a cosine term in the RRF score, per-source diversity penalties, and an
"evidence boost" multiplier:

- ×2.25 when `meta["kind"] == "correction"` or the source name contains `qf-correction-notice`
- ×1.45 when `meta` has `signed` / `signature` / `runtime_kem_verified`
- ×1.35 when `meta["status"] == "VERIFIED"` or `epistemic_tier` is `T1_VERIFIED` / `EMPIRICAL`
- up to ×1.36 when the source **file name** shares words with the query

The first three read trust from caller-set metadata, which `b1a2883` / `src/athena_corrections.py`
forbid: correction trust comes only from `athena_correction_registry`. The file-name boost
rewards the very field the eval scores (`expected_sources` are file names), so its gains are
suspect as benchmark fitting.

## Measured (v4 dev split, 76 items; snapshot `athena_vectors-20261125T002610Z.db`)

| Impl | hit@1 | hit@5 | MRR@10 | para_grp@5 | refusal_acc |
|---|---|---|---|---|---|
| `HEAD` 5729a5f | 0.800 | 0.923 | 0.845 | 0.800 | 0.091 (1/11) |
| worktree as found | 0.862 | 0.969 | 0.900 | 0.933 | 0.000 (0/11) |
| worktree minus trust + file-name boosts | 0.815 | 0.954 | 0.871 | 0.867 | 0.000 (0/11) |

Removing the trust boosts drops the correction tier from hit@1 1.000 to 0.400 (n=5): most of
that tier's gain came from the caller-set label. `promotion_gate.py` blocks **both** candidates
(`metric_regression_detected`: refusal 0.091 → 0.000). The test split was not run, so it stays
untouched for a future candidate.

## To revive

Build trust on `is_registered_correction()` (one bulk hash lookup per query, not per
candidate), drop the file-name boost, recover refusal, then score dev → gate → test.
