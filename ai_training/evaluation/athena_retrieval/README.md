# Athena retrieval evaluation

Measures whether Athena's search returns the document that answers a question. This is the
first QuantumFlex AI-lab deliverable: **no model or search change is promoted without a score
from here.**

- `eval_set_v1.jsonl`: 30 questions, each with the source(s) that answer it. Kinds: `lexical`
  (shares words with the passage) and `paraphrase` (different words, same meaning).
  **Status: draft.** Written by Claude from passages it read. It needs owner review: check that
  each expected source is the best answer and that no other document answers it equally well.
- `eval_retrieval.py`: scores any version of `AthenaVectorStore.similarity_search` on a **frozen
  snapshot** of the store (`~/qf-private/athena-eval-snapshots/`, read-only copy via the SQLite
  backup API). It never touches the live database.

```bash
./venv/bin/python3 ai_training/evaluation/athena_retrieval/eval_retrieval.py --snapshot --impl HEAD --impl WORKTREE
```

## Baseline (2026-11-24, snapshot athena_vectors-20261125T002610Z.db, 13,252 chunks)

| Implementation | hit@1 | hit@5 | MRR@10 |
|---|---|---|---|
| committed `a064814` | 0.667 (20/30) | 0.867 (26/30) | 0.767 |
| uncommitted working tree (Antigravity session, "retrieval v2") | 0.700 (21/30) | 0.933 (28/30) | 0.802 |

Full per-item report: `ai_training/model_reports/athena_retrieval_baseline_2026-11-24.json`.

## How to read it

- **30 items is small.** A difference of one or two questions is within noise. v2 is not
  shown to be better or worse; it is not shown to regress.
- The KEM correction question (ATH-029) ranks #1 under **both** versions. The earlier failure
  came from different wording ("Which KEM did QuantumFlex telemetry use..."). So the 2.2x
  correction boost in v2 is not what makes the difference on this set. Retrieval is sensitive
  to wording.
- Persistent misses (both versions): ATH-026 (port 9444 + OpenSSL version), ATH-009 (split
  TLS magic). Several "rank 2" misses lose to `TRUTH_LOG_MASTER.md` (166 chunks), which
  crowds results.

## Next

1. Owner reviews the 30 items (mark `review_status: reviewed`).
2. Grow to 100+ items, including questions with **no** answer in the store (the system should
   refuse rather than guess) and wording variants of the same question.
3. Only then compare search changes or models, and promote only with a measured gain.
