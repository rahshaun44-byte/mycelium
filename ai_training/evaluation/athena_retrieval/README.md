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

## v2 benchmark (2026-11-24): 156 questions

`eval_set_v2.jsonl` (drafted by the Antigravity session, checked by Claude; **still needs owner
review**): v1's 30 unchanged, plus paraphrase groups, 16 ambiguous and 20 **unanswerable**
questions (Athena should refuse). All expected sources exist in the store; no privacy or
credential hits. Scorer: `eval_retrieval_v2.py`.

| | committed `ac1d1f1` | working-tree "retrieval v2" |
|---|---|---|
| hit@1 (136 answerable) | 0.728 | 0.772 |
| hit@5 | 0.890 | 0.904 |
| MRR@10 | 0.793 | 0.830 |
| all paraphrases of a question in top 5 | 0.686 | 0.743 |
| correction tier (n=5) | 0.600 | 1.000 |
| **refusal accuracy (20 unanswerable, cosine < 0.58)** | **0.350** | **0.200** |

- Paired on the same questions, v2 wins 10 and loses 4 at hit@1. Sign test p = 0.18: a likely
  but **unproven** gain.
- **Refusal by similarity threshold does not work for either version.** Unanswerable
  questions score 0.42–0.75 cosine; the 10th percentile of answerable ones is 0.65. No
  threshold separates them. v2 makes it worse (its boosts lift scores for everything).
  Refusal needs a different signal (an LLM grounding check or a reranker), measured here.
- `promotion_gate.py` verdict: **REJECT_AND_KEEP_BASELINE** (refusal accuracy regressed).
  `ai_training/model_reports/promotion_verdict_retrieval_v2_2026-11-24.json`.
- Open concern with v2: its 2.2x boost trusts a `kind: correction` tag that the ingesting
  caller sets. Boosts should key on a trusted source, not self-declared metadata.
