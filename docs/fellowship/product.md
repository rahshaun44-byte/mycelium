# Product

## What we are building

QuantumFlex / Mycelium: a self-hosted security and telemetry system for a single host,
being hardened from a prototype that *reports* security state into a deterministic,
fail-closed admission system. Python control plane (sentinel, mcp_layer, amara, api_node)
plus a C++20 evidence/ledger engine, sharing Postgres. Signed telemetry flows Yoga → Kafka
(g6pro, SASL_SSL) → consumer → AMARA Postgres → engine ledger. The Pixel 11 Pro is the HUD
and out-of-band signer. `ai_training/` is the local AI lab: Athena's retrieval and grounding
are benchmarked, and no search or model change ships without passing the promotion gate.

Governing principle: absence of evidence is never interpreted as verification.
Every security claim must resolve to one distinct verification state — verified,
observed-unverified, missing, stale, failed, simulation/dev, or admitted — and
NULL/None, swallowed exceptions, missing modules, simulation paths, and fallback
evaluators must never collapse into a success.

## Who it is for

A single operator (Rocky) running one primary host (qfx-yoga) with g6pro (Kafka), the Pixel
(HUD/signer) and a quarantined legacy worker (qfx-pavilion). No multi-tenant users. The
engineering record also serves Rocky's job search: claims in it must be measured, never padded.

## What success looks like

- Every gate decision traces to hardware-anchored evidence (TPM 2.0, PCR/IMA replay) or
  denies — no simulation path reachable in production.
- Verification states are typed and distinct end-to-end; no state is inferred from absence.
- Admission is fail-closed on DB loss, anchor loss, stale evidence, or evaluator unavailability.
- Athena finds the right evidence and refuses when it has none, measured on a reviewed benchmark.

## Out of scope

Multi-node replication in practice (single node today); Plane C research (AQFP, Seebeck,
LT fountain codes); pushing to the default branch (feature branches push to private origin);
fine-tuning 7B models locally (no GPU).

## Constraints

Operator executes or orders every action under QF-ALIGN; recovery never grants authority;
credited attack entropy is 0; the agent does not write ~/.local/libexec. Check the sealed-file
list before editing; never delete ledger.dat or evidence.journal; no capture of household
devices; no credential claims (the owner holds none); near-$0 budget.
