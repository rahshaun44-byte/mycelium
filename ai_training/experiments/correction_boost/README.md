# Correction boost: REJECTED by promotion_gate, parked, not deployed (2026-11-25)

Step 2 of owner fixes (step 1: Pocket approvals + `scripts/athena_apply_fixes.py`, `1a979d5`).
Steps 4–5 of `../retrieval_v2/README.md`.

## What it does

`athena_vector_db.correction_boost.patch` (against `sentinel/intelligence/athena_vector_db.py`):
after the usual fused ranking, any candidate in the top 50 whose **exact text** hashes to a
sha256 in `athena_correction_registry` has its score doubled (`CORRECTION_BOOST = 2.0`). Caller
metadata never counts (a forged `chunk_sha256` or `kind=correction` earns nothing), one changed byte
loses the boost, and an unreachable registry means no boost. The registry set is cached for 60 s.

Tests: `test_athena_correction_boost.py` (outside the default suite; run it with the patch applied).
Disabling the boost makes the rank test fail (rank 8 → 8), so the test measures the boost.

## Result (eval v4, 168 q, snapshot `athena_vectors-20261125T175921Z.db`, registry = 1 row)

| | hit@1 | hit@5 | MRR@10 | refusal acc |
|---|---|---|---|---|
| HEAD `1a979d5` | 0.735 | 0.890 | 0.796 | 0.219 |
| boost | 0.743 | 0.897 | 0.805 | 0.219 |

- Correction tier (n=5): hit@1 0.60 → **1.00** (ATH-077 unranked → 1, ATH-079 3 → 1).
- **ATH-133** ("How do we recover the QuantumFlex stack after a crash or migration?") 1 → 2: the
  KEM notice, which mentions "recovered", jumped to #1 on a question it does not answer. This is the
  failure that sank retrieval v2: a boost drags a correction into unrelated answers.
- `promotion_gate.py`: **REJECT_AND_KEEP_BASELINE**, `no_measurable_improvement` (every gain is
  under 0.01: only 5 of 136 answerable questions touch the one registered fix).

Files: `eval_v4_report.json`, `promotion_gate.json`.

## Why it was not tuned until it passed

One registered fix and 168 questions: changing the window or factor until the gate says PROMOTE
would fit the test set, not improve Athena. Revisit when there are real owner fixes, each with its
own eval question (expected source `qf-owner-correction`), and add a relevance floor so a fix is
boosted only when it is already close to the question (ATH-133 must not regress).

## Re-run

```bash
git apply ai_training/experiments/correction_boost/athena_vector_db.correction_boost.patch
set -a; . ~/projects/beta/secrets/athena_reader.env; set +a   # the boost reads the real registry
./venv/bin/python3 ai_training/evaluation/athena_retrieval/eval_retrieval_v2.py \
  --set ai_training/evaluation/athena_retrieval/eval_set_v4.jsonl --impl HEAD --impl WORKTREE --out /tmp/r.json
./venv/bin/python3 ai_training/training_pipeline/promotion_gate.py --baseline /tmp/r.json --candidate /tmp/r.json \
  --baseline-impl git:<HEAD> --candidate-impl worktree
git apply -R ai_training/experiments/correction_boost/athena_vector_db.correction_boost.patch
```

Live in this commit (not parked): `src/athena_corrections.py` reads `DB_USER`/`DB_PASSWORD`
(athena-node's `athena_reader` login) when `ATHENA_DB_*` is unset, and gains `registered_hashes()`.
Before, any live registry lookup would have failed closed for lack of `ATHENA_DB_USER`.
