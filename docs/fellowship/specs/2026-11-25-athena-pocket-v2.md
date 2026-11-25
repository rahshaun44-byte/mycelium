# Athena Pocket v2 — design (2026-11-25)

**Owner goal (Rocky):** "use the LLM fluidly from Pixel to Yoga to get things done … not cheaply
built … ease of use top priority … do everything I need to do just like we are."

## Two tracks

1. **Full work = Claude Code on the Yoga, driven from the Pixel** (Remote Control). That is the
   only way to get "just like we are" (tools, repo, tests) from the phone. Pocket links to it;
   it does not imitate it with a 4B local model.
2. **Pocket = the fast, private, local companion.** Chat, conversations that follow you between
   devices, one-tap safe operations, and training.

## Pocket v2 scope

| Area | Behaviour |
|---|---|
| Chat | Streams word by word. Two modes on one chip: **Athena** (answers from your documents, cites sources, single-turn) and **Quick** (Qwen3 4B, multi-turn, live status in context). |
| Threads | Stored on the Yoga (SQLite, 0600, `~/.local/state/quantum-flex-mycelium/athena_pocket.db`). Start on the Pixel, continue on the Yoga at the same URL. Drawer on phone, sidebar on desktop. |
| Do | One-tap operations from a fixed allowlist, each with a confirm sheet: health sweep (read-only), restart an allowlisted service, run the training cycle now. Never the engine, `amara-matrix` or `opa-immune` (ordered restart + gate). Every action logged (0600). |
| Train | Unchanged (owner verdicts, impact panel). |
| Hand-off | "Open Claude Code" link once Remote Control is set up. |

## Rules carried over

- Owner-only for verdicts, feedback attribution and **all actions** (Tailscale login or Pixel IP).
  On the Yoga, use the tailnet HTTPS URL so the login header is present.
- The model never triggers an action. Actions are buttons the owner taps.
- 👍/👎/fix still feed the daily training cycle (exchange log format unchanged).
- Athena's model and Modelfile are not changed here (sealed; any change goes through the AI lab).
- No sealed file is edited. `athena_api.py` (gitignored, unsealed) gains `/query/stream`, sharing
  the prompt builder with `/query` so the two cannot drift.

## Left to the builder

Markdown rendering (safe subset), desktop breakpoints, exact copy text, action result cards.
