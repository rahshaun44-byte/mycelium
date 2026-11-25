# Codebase Map

**Project:** QuantumFlex / Mycelium
**Generated:** 2026-10-08 (branch `wip-2026-09-30` @ `06c0829`)
**Updated:** 2026-11-24 (branch `feat/qf-autopilot-ops-ipc-honesty` @ `4828d0c`, 53 commits since the 2026-11-23 update; prior update `15c49c2`)
**Stack:** Python 3.14 control plane / OPA Rego (+ Wasm) policy / C++20 engine (CMake, libpqxx, SQLite, OpenSSL 3.5) / Rust + Go admission & telemetry crates / Kafka (SASL_SSL) / Android (Kotlin + Rust core) / PostgreSQL in podman

The agent read this from the working tree on 2026-11-24. CLAUDE.md is the authoritative runtime record (nodes, units, seal and restart order). This map says where code goes and what to watch. Where the two disagree on runtime facts, trust CLAUDE.md.

---

## Stack

- **Python runtime:** 3.14, venv `~/mycelium/venv` → `~/.venv/qflex`. `immune-daemon` uses the repo-local `.venv`. No lockfile. Requirement sets: `requirements.txt` (root), `sentinel/requirements.txt`, `mcp_layer/requirements-worker.txt`, `api_node/requirements.txt`.
- **Policy:** OPA Rego in `sentinel/policies/*.rego` (one package per file, `import rego.v1`). It is compiled to Wasm by `scripts/build_membrane_wasm.sh` and evaluated in-process by `sentinel/policies/wasm_gatekeeper.py`, or over HTTP by `opa-immune` (`127.0.0.1:8181`), which also loads `~/Documents/qf/policies/quantum_admission.rego`.
- **C++ engine:** C++20, `CMakeLists.txt`, pkg-config deps. The crypto/QFXK wire package is `quantumflex/`, admitted via `cmake/AdmitQuantumFlex.cmake`. Targets: `quantum_flex_engine`, `sentinel_push`, `qf_genesis_tool`, `test_verified_core`, `test_evidence_journal`, `test_differential_core`. Build dirs `build_check/` (live), `build_ipcfix/`, `build_clean/` and `build_recovery_check/` are all gitignored.
- **Rust:** `quantumflex-telemetry/` (PCR 10 IMA replay), `quantumflex-ghost-sink/` (zero-authority anomaly sink, loopback `:19443`), `quantum-flex-sdk/`, `quantumflex-mobile-sentinel/rust-core/`.
- **Go:** `quantumflex-admission/` (gatekeeper, verifier, OPA parity).
- **Android:** `quantumflex-mobile-sentinel/` (Gradle, `app/`). This is the Pixel sentinel: native beacon from `SentinelService`, LiteRT-LM on the Tensor G6 NPU, and the StrongBox operator key.
- **Messaging:** Kafka broker on g6pro, **SASL_SSL `:9094` only** (SCRAM, deny-by-default ACLs; plaintext `:9092` is retired). Producer: `scripts/qf_kafka_telemetry_forwarder.py`. Consumer: `api_node/kafka_consumer.py`. Client security: `src/kafka_security.py`. PKI/ACL tooling: `scripts/kafka/`.
- **Database:** backend #1 is the podman container `amara-matrix` (`postgres:15-alpine`) on `127.0.0.1:5432`, db `telemetry`. Backend #2, `logistics-pg` (`:5433`), does not exist, so the engine runs with Postgres disabled. Schema SQL: numbered migrations go in `scripts/sql/NNN_*.sql` (latest `008_ledger_anchors.sql`). Legacy SQL at the repo root and in `sentinel/swarm_schema.sql`.
- **Testing:**
  - Python: pytest. `pytest.ini` sets `testpaths = tests pqc-immune-daemon` and `pythonpath = .`. **1714 tests collected (2026-11-23).** Run with `~/mycelium/venv/bin/python3 -m pytest -q`.
  - C++: there is no CTest. Build and run `build_check/test_evidence_journal`, `test_verified_core` and `test_differential_core` directly. The crypto package has its own tests in `quantumflex/tests/`.
  - Rego: `opa test sentinel/policies/`. Go: `go test ./...` in `quantumflex-admission/`. Rust: `cargo test` per crate. Solidity: `test/solidity/` (Foundry, `foundry.toml`).
  - CI: `.circleci/config.yml`.
- **Package managers:** pip (no lock), cargo, go modules, Gradle, Foundry. Do not add another one.
- **Local LLM:** system `ollama.service`, loopback `:11434`. Consumers read `OLLAMA_HOST`/`OLLAMA_URL`/`OLLAMA_MODEL`/`ATHENA_MODEL`/`EMBED_MODEL` from the repo `.env`. `EMBED_MODEL=nomic-embed-text:latest` (the 2026-10 mismatch is fixed). Any new model reference must name a pulled model or read an env var.

## Architecture

Four planes. Keep them separate when you reason about a change.

**1. Admission (Python measures, policy decides).**
`sentinel/invariant_gate.py` `check_*()` → `query_opa_invariant()` (Wasm first, then HTTP `OPA_INVARIANT_URL`, then DENY) → `sentinel/policies/reserve_invariant.rego` (`package quantumflex.invariant`) → `log_invariant_audit()` → `invariant_audit_ledger`. A composite ADMIT requires solvency, anchor, PCR15 and attestation to all be `allow`.

**2. Telemetry → evidence (live).**
`scripts/qf_kafka_telemetry_forwarder.py` (Yoga; Ed25519-signed envelopes `{v,key_id,event_id,signed,sig}` via `src/telemetry_signing.py`; **idempotent producer**, kafka-python 3.0.13, request timeout 10 s; spools to `telemetry_spool.jsonl`) → Kafka on g6pro `:9094` (SASL_SSL/SCRAM) → `api_node/kafka_consumer.py`. The consumer verifies against the pinned key, stores to `telemetry_log` (append-only, `event_id` UNIQUE), **seeks back and retries a failed pulse** rather than committing past it, and survives `CommitFailedError` (30 s session). KEM is read from the producer's real fields (`configured_kem`, `runtime_kem`, `runtime_kem_verified`) and labelled "(configured, runtime unverified)" unless verified. Then `src/ledger_bridge.py` (`QF_LEDGER_BRIDGE=1`, drop-in `70-ledger-bridge.conf`, **on**) → `src/engine_ipc.py` `TELEMETRY|` over mTLS `:9444` → `LocalNode::append_evidence` → `EvidenceJournal` (durable, hash-chained, `JournalCorruption` refuses boot) → root recorded in `ledger_anchors`. Historical 'KEM NULL' rows are corrected beside the log, never in it: `telemetry_kem_annotations` + view `telemetry_log_kem_annotated` (migration 009). Open design: `docs/design/SIGNED_ENVELOPE_PERSISTENCE.md`.

**3. Engine (C++).** `src/main.cpp` → `LocalNode` (`src/core/local_node.cpp`). It boots ACTIVE when `ledger.dat` exists and UNINITIALIZED when it does not. The object graph is described in CLAUDE.md. The IPC honesty fix (`b670dda`, re-signed `87a333a`) makes `STATUS` return `ACK|ACTIVE|<state root>` or `ERR|NODE_<STATE>`.

**4. Provenance / seal (the real lock).**
`scripts/generate_provenance_manifest.py` → `release/PROVENANCE_MANIFEST.{json,sig}` (Ed25519 A5 key, Vault Transit backend) → checked at engine start by the libexec judge `~/.local/libexec/quantumflex/verify-provenance`. `scripts/verify_provenance_manifest.py` only points at that judge. The QF-PRODUCTION-01 seal is verified with `scripts/qf_production_01_ceremony.py --verify-seal`. Evidence receipts are handled by `scripts/qf_verify_receipt.py` (Ed25519 detached signatures; it runs its own test pass).

**5. AI lab (`ai_training/`).** Measures before it promotes. `evaluation/athena_retrieval/eval_retrieval_v2.py` scores any version of `AthenaVectorStore.similarity_search` (`HEAD`, `WORKTREE`, a rev or a file) on a frozen read-only snapshot (`~/qf-private/athena-eval-snapshots/`) against `eval_set_v2.jsonl` (156 questions, draft pending owner review). `eval_grounding.py` makes a local model refuse or quote, and verifies the quote against the retrieved passages. `training_pipeline/`: `privacy_scrubber` → `dataset_registry` (train/eval isolation incl. near-duplicates) → `approval_gate` (explicit ids, interactive TTY only, hash-chained ledger) → `promotion_gate` (required safety metrics fail closed). Reports in `model_reports/`. Rejected work is parked in `experiments/` (retrieval v2).

Side planes, each with its own entry point:
- **Crypto agility:** `pqc-immune-daemon/immune_daemon.py` + `membrane_health.rego` → rewrites `mcp_layer/crypto_provider.conf`.
- **LLM swarm:** `mcp_layer/controller.py` → `task_queue` → `mcp_layer/swarm_worker.py`. Providers live in `mcp_layer/providers/`. The SWE pipeline is `mcp_layer/autonomous_swe_pipeline.py`.
- **Mesh:** `mcp_layer/mesh_{discovery,registry,router}.py` + `ip_collision_guard.py`.
- **Operator HUD / bot:** `mcp_layer/qf_bot/` (`bot_server.py` on `:9001`: beacon, device auth, mobile bundle, `ui/`).
- **Settlement (sandbox only):** `api_node/circle_usdc_settlement.py`, `circle_sandbox_transport.py`, `settlement_recovery.py` (ARC-TESTNET). Stripe ingress is `api_node/stripe_live_webhook.py` (`:8443`).
- **Audit autopilot:** `scripts/qf_audit_goal_engine.py`, `qf_audit_autopilot.py`, `tools/qf_audit.py`. Sandbox via `scripts/run_audit_sandbox.sh` / `Containerfile.audit`. Targets in gitignored `audit_targets/`.
- **Ops alerting:** `scripts/qf_network_sentinel.py` and the Telegram alert router (`~/.local/libexec/quantumflex/qf_telegram_alert_router.py`, outside the repo).
- **Backup:** `scripts/qf_mcp_layer_backup.sh` (gitignored `mcp_layer/` → `~/qf-private/mcp_layer-snapshots/` + g6pro, checksum + restore test; timer `qf-mcp-layer-backup.timer` 02:30).
- **Guards:** `scripts/check_credential_claims.py` (pre-commit; blocks professional-credential claims); `tests/test_household_network_boundary.py` (no capture/scanning tools).

Key files:
- `sentinel/invariant_gate.py`: composite admission.
- `api_node/kafka_consumer.py` + `src/ledger_bridge.py` + `src/engine_ipc.py`: the telemetry→evidence seam.
- `src/core/local_node.cpp`, `src/core/evidence_journal.cpp`, `src/core/ipc_server.cpp`: engine state, durability and wire.
- `release/PROVENANCE_MANIFEST.json`: what the engine is allowed to be.

## Structure

    src/core/ include/quantum-flex/   C++20 engine (GLOB, CONFIGURE_DEPENDS)
    src/*.py                         34 Python domain modules (ledger_bridge, engine_ipc, kafka_security,
                                     attestation, financial/revenue, governance) — importable as `src.<mod>`
    quantumflex/                     C++ crypto + QFXK wire package, own tests and governance/
    sentinel/                        IDS, invariant gate, policies/ (Rego + Wasm), learning/, intelligence/
    pqc-immune-daemon/               crypto-agility loop + its own Rego copy and tests
    ai_training/                     AI lab: evaluation/, training_pipeline/, experiments/, model_reports/
    mcp_layer/                       swarm, Athena API, mesh, providers/, qf_bot/, security/, escrow/
    api_node/                        FastAPI gateway, Kafka consumer, settlement, Stripe webhook
    amara/                           dashboard (:8000)
    quantumflex-mobile-sentinel/     Android Pixel sentinel (app/, rust-core/)
    quantumflex-*/ quantum-flex-sdk/ Rust (telemetry, ghost-sink, sdk) and Go (admission)
    qfx-provenance-seal/             seal: python/, policy/, schema/
    host-trust/                      source of the libexec verify-provenance judge
    release/                         signed provenance manifest + sig
    scripts/                         operator scripts; kafka/, sql/, audit/, assurance/ subdirs
    tools/                           operator tools, C++ tool mains and C++ test mains
    tests/                           pytest suite (flat)
    test/solidity/ contracts/ formal/  Foundry tests, contracts, formal proofs
    docs/                            runbooks, evidence/, assurance/, audits/, handoff/, fellowship/
    systemd-backup/                  BACKUP unit files (live units: ~/.config/systemd/user/)
    logs/ benchmarks/ out/ artifacts/  benchmark and run output (much of it committed)

**Where to add new code:**
- New invariant / measurement: a `check_<name>()` in `sentinel/invariant_gate.py` returning `domain`, `resource_type`, `telemetry_timestamp`, `max_staleness_seconds`. Add the matching arms to `sentinel/policies/reserve_invariant.rego`.
- New Rego rule: `sentinel/policies/<name>.rego` with a sibling `<name>_test.rego`. If it is evaluated in-process, rebuild `<name>.wasm` and keep `tests/test_wasm_parity.py` green.
- New Python domain module (no service of its own): `src/<snake_name>.py`, imported as `from src.<name> import …`. Test it in `tests/test_<name>.py`.
- New service-facing code: inside the owning component (`api_node/`, `mcp_layer/`, `sentinel/`). Put a backup unit in `systemd-backup/`. Never edit live units from the repo.
- New Python test: `tests/test_<module>.py` (pytest, flat). Tests that touch live rows must restore them (see `56ea0ea`).
- New engine class: `include/quantum-flex/<snake>.hpp` + `src/core/<snake>.cpp`, then re-run cmake. A C++ test goes in `tools/test_<snake>.cpp` with an `add_executable` in `CMakeLists.txt`.
- New crypto/wire primitive: `quantumflex/src/{crypto,wire}/` + `quantumflex/tests/`. Never put one in `src/core/`.
- New engine IPC verb: `src/core/ipc_server.cpp` / `local_node.cpp`, plus the Python side in `src/engine_ipc.py`. Non-ACTIVE states must refuse mutations.
- Kafka change: producer `scripts/qf_kafka_telemetry_forwarder.py`, consumer `api_node/kafka_consumer.py`, auth in `src/kafka_security.py`, broker/ACL in `scripts/kafka/`. Keep SASL_SSL only.
- SQL migration: `scripts/sql/NNN_<name>.sql`, next number `010`. Before it runs: pg_dump to `~/qf-private/db-backups/`, rehearse on a restore **with owners** (not `--no-owner`), single transaction. Corrections to append-only tables go in a new append-only table + view (009 pattern), never UPDATE.
- Backfill/repair script: dry run by default, `--apply` to write; refuse to write after an incomplete source scan (see `scripts/qf_backfill_kem_annotations.py`).
- AI lab: eval sets `ai_training/evaluation/<task>/eval_set_vN.jsonl`; scorers beside them; reports `ai_training/model_reports/<task>_<date>.json`; tests `tests/test_ai_training_pipeline.py` / `tests/test_athena_eval_harness.py`. Never name a script `run_*.py` or `run_*.sh` (gitignored).
- Operator script: `scripts/<verb>_<noun>.{sh,py}` or `scripts/qf_<noun>.py`.
- Custody/recovery: `tools/qf_*.py` / `tools/qf_*.cpp`, tested with synthetic secrets only. Never print, argv-pass or write secret bytes.
- Evidence and audit reports: `docs/evidence/` or `docs/assurance/`. Anything about third-party vulnerabilities stays uncommitted until disclosed (see Concerns).
- Android: `quantumflex-mobile-sentinel/app/` (Kotlin), native code in `rust-core/`.

## Conventions

**Naming:**
- Python: snake_case modules and functions, PascalCase classes, SCREAMING_SNAKE constants.
- Rego: snake_case rules, `is_<x>_resource` / `<x>_valid` predicates, SCREAMING_SNAKE verdicts (`ADMIT`, `DENY`, `NOT_ATTESTED`).
- C++: snake_case files and methods, PascalCase types, `[[nodiscard]]` + trailing return types, namespace `quantumflex`.
- Go: enumerated `ERR_*` reason codes. Wire/IPC replies are fixed tokens (`ACK|…`, `ERR|…`).

**Error handling:**
- Fail closed. An unreachable evaluator, DB, TPM, OPA or engine is DENY or `ERR|`, never ADMIT or `ACK`.
- No `except …: pass` in new or touched code. Record the failure as an explicit state (`UNAVAILABLE_*`, `ERROR_*`) that policy denies.
- Never derive "verified" from absence, a default, a fallback branch or an env flag.
- Durable state that cannot prove its own integrity refuses to start (`JournalCorruption`).
- Audit and ledger writes report their own failure. Do not print "committed" without a commit.
- Side paths never block the main path (the ledger bridge uses an outbox and does not block telemetry), but their failures are logged.

**Imports:** stdlib, then third-party, then local. Optional deps are guarded and degrade to DENY.

**Patterns in use:**
- Policy decides, Python measures.
- New capability ships **off by default** behind an env flag (`QF_LEDGER_BRIDGE=1`) with "NOT DEPLOYED" in the commit subject until signed and enabled.
- Evaluate, then gate: search/model changes are scored on the frozen snapshot and pass `promotion_gate.py` before they ship; rejected changes are parked in `ai_training/experiments/`, not deleted.
- Changes to provenance-covered artifacts need a re-sign (`release(a5): …`) before restart, or the engine gate refuses to start.
- Commit messages: `type(scope): summary` — `feat(kafka):`, `fix(engine-ipc):`, `release(a5):`, `chore(systemd-backup):`, `docs(handoff):`.

## Concerns

Checked 2026-11-24 against the working tree (clean except the untracked simulator).

- **Sealed files.** 23 artifacts in QF-PRODUCTION-01 (root `6282910975d5bc22…`) and 15 in the provenance manifest, including `sentinel/policies/gatekeeper_attestation.rego` and `mcp_layer/qf_bot/bot_server.py`. Check the list before editing; a change blocks engine boot until the owner reseals.
- **Athena refusal is weak.** Similarity cutoffs cannot separate unanswerable questions (0.35 at best). The grounding check refuses 20/20 but falsely refuses 25%, and its unanswerable set is mostly off-topic. Retrieval v2's 2.2x correction boost trusts caller-set metadata; it must key on an owner-approved registry before it returns.
- **Eval sets unreviewed.** `eval_set_v1/v2.jsonl` are drafts written by agents. Scores are provisional.
- **Simulator overclaims.** `docs/quantumflex_triage_simulator.html` (untracked) shows hard-coded latencies as measured, including an uninstalled model. Keep it out of git until measured.
- **Memory alert noise.** The Telegram router warns every 5 min when `/swapfile` holds > 64 MiB, even with RAM free. The threshold lives in libexec (owner's).
- **The repo has remotes.** Origin is private; `mycelium-public` is published by cherry-pick only. Third-party vulnerability material (Cantina, USDT0) stays uncommitted. Stage files by name, never `git add -A`.
- **Swallowed exceptions.** ~110 multi-line `except …: pass` sites across the Python components (115 on 2026-11-23).
- **`src/` mixes C++ and Python.** Python domain modules (including financial and revenue engines) sit beside `src/core/`. Do not add C++ outside `src/core/`.
- **Wasm/Rego drift risk.** Only `tests/test_wasm_parity.py` checks it. Run `scripts/mutation_ratchet.py` after Rego edits.
- **Repo-root clutter.** Empty `Local`, `Shamir`, `mTLS`; root `.db` files; Windows `.ps1` launchers; committed `logs/`. Remove only by operator order.
- **Unsafe tool.** `tools/rotate_credentials.py` writes Windows paths into `.env`. Use `tools/rotate_credentials_linux.py` or nothing.
- **97 extra git worktrees** (98 including main), many dirty or unmerged. Review each before removing.
- **Telemetry signing key** is a file, not hardware-backed; no revocation list.
- **Hardcoded node ID.** `include/quantum-flex/replication_layer.hpp` (TODO).

Resolved since 2026-11-23: durable evidence live (journal + ledger bridge on); env-flag attestation removed; audit "Committed" print now conditional on `audit_committed`; `wasm_gatekeeper.py` shebang fixed; `pytest.ini` registers `network`; Go Ghost sink no longer hardcodes `10.88.0.50`; release manifest committed and clean; Kafka consumer data loss (skip on failure) and producer retry duplicates fixed.
Resolved since 2026-10-15: `EMBED_MODEL` now `nomic-embed-text:latest`; `ledger.dat` is 0600; recovery/Shamir path retired (`923674e`); IPC `STATUS` honesty; Kafka plaintext and Funnel retired (`b131226`).
