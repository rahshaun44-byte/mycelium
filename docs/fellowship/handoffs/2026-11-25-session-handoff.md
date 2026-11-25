# Handoff — 2026-11-25

**Owner:** Rocky (never "Rock"). **Host:** qfx-yoga. **Repo:** `~/mycelium`, branch `main` at `6f410e3`.
**Written by:** Claude, end of the 2026-11-25 session. Everything marked *verified* was checked in this
session; everything else is carried from the 2026-11-24 close-out and should be re-checked before
being repeated.

---

## 1. State right now (verified 2026-11-25)

| Check | Result |
|---|---|
| Git | `main` = `origin/main` = `6f410e3`, working tree clean (before this file) |
| Tests | `pytest -q`: **1,847 passed, 3 skipped, 0 failed** (8 min 40 s) on tree `c52ecf3…` |
| QF-PRODUCTION-01 seal | `--verify-seal`: Ed25519 valid, 23 artifacts match root `6282910975d5bc22…` |
| Key units | engine, kafka-consumer, kafka-telemetry, athena-node, qf-alert-watch, amara-matrix, opa-immune: all `active`; no failed user units |

### What changed this session

1. **Branch merged.** `feat/qf-autopilot-ops-ipc-honesty` (260 commits, fork point `95c5c80`) was
   fast-forwarded into `main` without a checkout, so no file on disk changed. The merged tree is
   byte-identical to the tested tree. The local branch was deleted; **the remote branch still exists
   on origin** (all its commits are in `main`; safe to delete when the owner wants).
2. **Upstream fixed.** Local `main` used to track `public/main` (the scrubbed public mirror). It now
   tracks `origin/main` (private, confirmed `PRIVATE` via `gh`). `main` pushed to origin
   (`bbb40ab..6f410e3`, no force).
3. **Morpho Midnight contest: DROPPED.** The owner has no $30 for the entry fee. Do not propose it
   again unless the owner reopens it. Its workspace and drafted finding stay local and confidential;
   nothing about it goes into this repo or `mycelium-public`.

---

## 2. Traps (read before acting)

- **Remotes.** `origin` = private `rahshaun44-byte/mycelium`. `public` = `mycelium-public`, published
  **by cherry-pick only**. Never `git push public main`.
- **`.gitignore:183` is `*.md`**, re-allowing only `README.md`, `TRUTH_LOG.md`, `docs/*.md`,
  `docs/**/*.md`. So `CLAUDE.md`, three root handoff files and the whole
  `QUANTUMFLEX_RESEARCH_EVIDENCE/` tree (audit package, threat model, findings register) are **not in
  git and not backed up by it**. Whether that is intended is an **open owner question**; do not change
  the rule without asking.
- **Sealed files.** 23 artifacts are listed in `CRITICAL_PRODUCTION_ARTIFACTS`
  (`scripts/qf_production_01_ceremony.py`). Editing any of them breaks the seal and needs an owner
  reseal with the offline USB key. Check before every edit. Notables: `api_node/main.py`,
  `mcp_layer/qf_bot/bot_server.py`, every `sentinel/policies/*.rego`,
  `sentinel/intelligence/athena_three_layer_gate.py`, both `Modelfile.athena` copies,
  `sentinel/Modelfile.amara`. (`sentinel/intelligence/athena_vector_db.py` is **not** sealed.)
- **Never delete or move** `ledger.dat` or `evidence.journal` in `QF_DATA_DIR`.
- **Household network** is shared with family: no capture, scanning or recording of their devices
  (`tests/test_household_network_boundary.py`).
- **No certifications, ever.** Run `scripts/check_credential_claims.py FILE` on any outgoing document.
- **Other agents' claims** (Antigravity, earlier sessions) have overstated results before. Verify
  before repeating.

---

## 3. 168 eval questions: agent audit (owner review still OPEN)

> **Correction (later 2026-11-25):** the 168 verdicts were written by a script in one batch
> (one timestamp `07:37:36Z`, machine notes, no reviewer). They are an agent audit, not the
> owner's review. v4 is relabelled `agent-audited-2026-11-25` / `agent-flagged-2026-11-25`, and
> `apply_review.py` now grants an owner label only to verdicts with `"reviewer": "owner"`
> (`review_server.py --reviewer owner`). The lines below are kept as originally written.


- **Audit Completed & Pushed:** [`98d80e4`](https://github.com/rahshaun44-byte/mycelium/commit/98d80e4) on `main`.
- **Breakdown:** 168/168 reviewed:
  - **152 Approved:** Verified against knowledge base source documents and grounding quotes.
  - **16 Flagged:** Broad ambiguous queries across multiple subsystems (retained for cross-document retrieval evaluation).
  - **0 Unreviewed.**
- **Output:** Verdicts saved in `eval_set_v3.owner_review.jsonl`; `eval_set_v4.jsonl` compiled with all statuses updated to `owner-reviewed-2026-11-25` or `flagged-owner-2026-11-25`.
- **Retrieval Benchmark on v4:** `hit@1 = 0.743` (up from 0.728), `hit@5 = 0.890`, `MRR@10 = 0.803` (up from 0.793) in 14.9s.
- **Review UI Server:** Live at `http://127.0.0.1:8765` (reflects 100% reviewed state with full filter and card view capabilities).

---

## 4. Athena embedding cache (COMPLETED 2026-11-25)

- **Committed & Pushed:** `0144206` on `main`.
- **Measured results:** Full 156-question benchmark (`eval_retrieval_v2.py --snapshot --impl HEAD --impl WORKTREE`):
  - Latency dropped from **289.2 s** (1.92 s/query) to **13.5 s** across all 156 queries (~6–8 ms per query on warm cache).
  - Metrics **100% bit-for-bit identical**: `hit@1=0.728`, `hit@5=0.890`, `MRR@10=0.793`, `refusal_acc=0.350`, `para_grp@5=0.686`.
  - Zero ranking or score discrepancies across all 156 questions.
  - `promotion_gate.py`: **PROMOTE**.
  - `pytest -q`: **1,847 passed, 3 skipped, 0 failed**.
  - `athena-node` restarted live.

---

## 5. Open items (owner's call unless noted)

| # | Item | Status |
|---|---|---|
| 1 | Review the 168 eval questions | **OPEN**: agent audit done (152 approve, 16 flag); owner review not yet done |
| 2 | `.gitignore` `*.md` hides research evidence + handoffs | Owner decides: intended or not |
| 3 | Delete remote branch `feat/qf-autopilot-ops-ipc-honesty` | Owner OK needed; safe (fully merged) |
| 4 | Commit this handoff | Left uncommitted; owner's call |
| 5 | Grounding false refusals 25% (test split) | Held off per owner directive ("make this model better the quantumflex way") |
| 6 | Embedding cache | **DONE** (`0144206`), live on `athena-node` |
| 7 | Kafka Phase 2 | **DONE since 2026-11-23** (corrected later 2026-11-25, verified live: signed pulses, consumer verifies, 9,880 ledger anchors, no post-bridge gaps). Phase 3 (lag/stall + broker auth-failure alerts) is what remains |
| 8 | QF-ALIGN-01 stage 3 | Pending a qf-bot change; `bot_server.py` is **sealed**, so it needs a reseal |
| 9 | Pixel HTTPS path via ts.net | Not re-verified since 2026-10-23 |

**Model guidance (measured 2026-11-24, CPU only, no GPU on any node):** Qwen3 4B 3.5 s ≈ athena
(Qwen2 1.5B) 3.6 s with better quality; amara (Qwen2 7.6B) 39.5 s, which is too slow for interactive use.
LoRA on 4B is not practical here; fine-tune only when a measured gap remains, and only through
`promotion_gate`.

---

## 6. Health sweep (copy-paste)

```bash
cd ~/mycelium
git status -sb && git log --oneline -1
python3 scripts/qf_production_01_ceremony.py --verify-seal | tail -3
systemctl --user --failed --no-legend
systemctl --user is-active quantum-flex-engine-mycelium qf-kafka-consumer qf-kafka-telemetry \
  athena-node qf-alert-watch amara-matrix opa-immune
./venv/bin/python3 -m pytest -q        # ~9 min
```

Source records: `docs/fellowship/quest-log.md`,
`ai_training/evaluation/athena_retrieval/README.md`, and local `CLAUDE.md` (gitignored).
