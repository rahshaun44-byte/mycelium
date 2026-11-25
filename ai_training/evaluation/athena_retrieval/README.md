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

## Grounding check (2026-11-24): can Athena tell when it has no answer?

`eval_grounding.py`: retrieve top 5 (committed search), ask a local model (`qf-qwen3-4b-instruct-16k`)
to refuse or quote the answering sentence; the quote must appear in a retrieved passage
(markdown-insensitive, paraphrases rejected). Unverifiable quote = refusal.

| | similarity cutoff (0.58) | grounding check |
|---|---|---|
| unanswerable correctly refused (n=20) | 0.35 | **1.00** |
| answerable wrongly refused (n=136) | n/a | 0.25 |
| answerable with a verified quote | n/a | 0.75 |
| verified quote from an expected source | n/a | 0.775 |

- **Caveat: the 20 unanswerable questions are mostly easy** (Mars weather, Super Bowl, sourdough).
  Only about 4 are on-topic traps (FIPS certificate number, a Kafka offset for row #102, Azure
  subscription ID). 20/20 overstates real-world refusal. Next set needs on-topic near-misses:
  questions whose topic is in the store but whose specific fact is not.
- False refusals: in 27 of 34 the right document **was** in the top 5. The judge is strict, or the
  answer lay past the 1,500-character passage cut. 7 are retrieval misses.
- The model gave the wrong passage number 5 times; the checker credits the passage that contains the quote.
- Cost: about 16 s per question on CPU (no GPU). As a live step it would roughly double Athena's response time.
- Not yet a promotion candidate: there is no committed baseline for these metrics. This report is the baseline.

## eval_set_v3 and grounding prompt selection (2026-11-24)

`eval_set_v3.jsonl` = v2 + 7 label fixes (second answering sources found by reading the grounding
run) + 12 **near-miss unanswerable** questions (topic in the store, fact absent; each key term
checked absent) + a dev/test split by paraphrase group (dev 76, test 92).
Review status: agent-checked (flagged items read one by one), not yet owner-reviewed.

Prompt v2 was tried on **dev only**: false refusals 24.6% → 26.2%, right source 81.6% → 85.4%,
near-miss refusal unchanged (5/6). No gain on the primary metric, so **v1 stays**.
v1 on the held-out **test** split: near-miss refused 5/6, off-topic 15/15, false refusals 25.4%,
right-source rate 73.6%. A verified quote proves the text exists, not that it answers: watch
right_source_rate. Next lever: a larger judge or longer passages, not prompt wording.

Measured latency on this host (2026-11-24): Athena search ~2.1 s per query (it re-parses all
13k embeddings each time; caching the matrix is the obvious fix), embedding 27 ms, athena 1.5B
3.6 s / qwen3 4B 3.5 s / amara 7.6B 39.5 s for a short triage reply.

## eval_set_v4 (2026-11-25): agent-audited, not owner-reviewed

`eval_set_v4.jsonl` = v3 + one verdict per question from `eval_set_v3.owner_review.jsonl`
(152 approve, 16 flag; questions, sources and behaviours unchanged from v3). All 168 verdicts
share one timestamp (`2026-11-25T07:37:36Z`) and carry machine notes, so a script wrote them,
not the owner. Commit `98d80e4` labelled them `owner-reviewed`; they are now labelled
`agent-audited-2026-11-25` / `agent-flagged-2026-11-25` (flag notes in `agent_flag_note`).
Benchmark numbers on v4 are unaffected by the relabel.

`apply_review.py` now labels a verdict owner-reviewed only when its entry has
`"reviewer": "owner"`. `review_server.py` writes that only when started with
`--reviewer owner` (default `unattributed`). For a real owner review:

```bash
./venv/bin/python3 ai_training/evaluation/athena_retrieval/review_server.py --reviewer owner
# review at http://127.0.0.1:8765, then:
./venv/bin/python3 ai_training/evaluation/athena_retrieval/apply_review.py
```

Later entries override earlier ones per question, so owner verdicts supersede the agent batch.
