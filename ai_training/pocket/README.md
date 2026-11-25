# Athena Pocket

Your QuantumFlex companion on the Pixel and the Yoga: chat (streams word by word), safe one-tap
operations, and training. Design: `docs/fellowship/specs/2026-11-25-athena-pocket-v2.md`.

**Use the same link on both devices** so conversations follow you and you are recognised as the
owner: `https://quant-yoga-7-2-in-1-14akp10.tailad5805.ts.net/pocket/` (on the Yoga too, not
127.0.0.1, which carries no identity).

| Tab | What it does |
|---|---|
| Chat | **Athena** answers from your documents with sources; **Quick** (Qwen3 4B) is a fast general assistant that remembers the conversation. Stop button, copy, 👍/👎/✏️. Conversations saved in `~/.local/state/quantum-flex-mycelium/athena_pocket.db` (0600). |
| Do | Health check (engine, seal, telemetry, Pixel, training, disk, services), restart one of 10 allowlisted services (confirm sheet), run training now, and a link to Claude Code Remote Control for full work. Never the engine, `amara-matrix`, `opa-immune`. Log: `athena_pocket_actions.jsonl` (0600). |
| Train | As below. |

**Open:** `https://quant-yoga-7-2-in-1-14akp10.tailad5805.ts.net/pocket/` on the Pixel (tailnet
only). In Chrome: ⋮ → *Add to home screen*. Long-press the icon for **Ask** / **Train** shortcuts.

| Tab | What you do | Where it goes |
|---|---|---|
| Ask | Chat with Athena; 👍 / 👎 / ✏️ Fix each answer | `~/.local/state/quantum-flex-mycelium/athena_pocket_feedback.jsonl` (0600, not in git) |
| Train | One eval question per card: ✓ Looks right, ⚑ Wrong source, ↺ Should refuse/answer, Skip | `ai_training/evaluation/athena_retrieval/eval_set_v3.owner_review.jsonl` with `"reviewer": "owner"` |

Agent-flagged questions come first. After a review session, rebuild the eval set:
`./venv/bin/python3 ai_training/evaluation/athena_retrieval/apply_review.py`
(owner verdicts supersede the agent batch per question).

## How your judgements become training (daily, automatic)

`athena-training-cycle.timer` runs `training_cycle.py` every day at 04:00:

| Your action | Becomes | File (`~/qf-private/athena-training/`) |
|---|---|---|
| Train verdict | eval set rebuilt (`eval_set_v4.jsonl` in git, only if changed; commit the diff) | — |
| 👍 on an answer | a test question: "find these sources for this question" | `phone_eval.jsonl` |
| ✏️ Fix (👎 opens it) | a correction proposal with its SHA-256, pending your approval into `athena_correction_registry` | `correction_proposals.jsonl` |
| 👎 with no fix | listed as wrong, right source unknown | `needs_label.jsonl` |

Then it snapshots Athena's store (read-only copy, newest 7 kept plus the pinned baseline) and
scores the committed search on v4 and your phone set. Results: `status.json` (shown at the top of
the Train tab) and one line per day in `trend.jsonl`. A failed run exits 1; `qf-alert-watch` sends
it to Telegram.

What this does **not** do: retrain model weights (not practical on this hardware), or approve
corrections for you. Any search or model change must beat these sets:
`eval_retrieval_v2.py --set ~/qf-private/athena-training/phone_eval.jsonl --impl HEAD --impl WORKTREE`
then `promotion_gate.py`.

## Trust rules

- Verdicts are accepted only from the owner: `Tailscale-User-Login` = `QF_POCKET_OWNER_LOGIN`
  (verified live 2026-11-25: the Pixel sends it), or a forwarded client IP in `QF_POCKET_OWNER_IPS`
  (the Pixel's tailnet IPs). Everything else gets 403. A process on the Yoga as the same user can
  forge these headers on loopback; that is not a trust boundary and is not claimed to be one.
- 👎 and fixes are **proposals**. Nothing here writes to Athena's store or to
  `athena_correction_registry`; promoting a fix stays with the AI lab and `promotion_gate.py`.

## Run

Unit `athena-pocket` (backup: `systemd-backup/athena-pocket.service`), `127.0.0.1:8766`.
Tailnet path: `tailscale serve --bg --https=443 --set-path /pocket http://127.0.0.1:8766`.
Remove only this path with `tailscale serve --https=443 --set-path /pocket off`
(**not** `--https=443 off`, which also drops qf-bot at `/`). Tests: `tests/test_athena_pocket.py`.

## Known limit

Answers take ~30 s: Athena's model spends ~5 s reading its fixed instructions before each answer,
plus the retrieved passages. Search itself is ~0.2 s warm. Speed is an `athena-node` change
(its model file is sealed), not a Pocket change.
