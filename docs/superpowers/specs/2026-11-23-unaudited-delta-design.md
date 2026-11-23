# Unaudited delta isolation for the QF audit pipeline — design

Status: APPROVED WITH HARDENING (2026-11-23). Gate: new automation, target-scoring rewrites and
Telegram expansion stay frozen until this stage is verified end to end.

## Intent

Contest bugs concentrate in code changed since the last professional audit. The engine should say
exactly what changed between the audited commit and the pinned contest commit, explain why each change
matters, and rank where human attention goes. It identifies and ranks; it never writes or runs
security tests on its own. **Repository history, not file appearance, decides whether code is unaudited.**

Evidence that motivated it (QF-AUDIT-010): Cantina and TrustSec both audited vault-v2 at
`6476e9d91245b0934377ef09edd201f6bf0e46ec`. Against the contest commit `bbeda7b2`, 32 files under
`src/adapters` changed; the enter-gate contracts and factories did not exist at the audited commit;
`MidnightAdapter.sol` moved to `src/adapters/midnight/` and grew from ~570 to 864 lines.

## Goals

1. Registry: `scope_paths` (list) per goal. Audited baseline recorded as human facts
   `audited_commit` and `audit_report_ref` (both may be null) via `qf_audit_autopilot.py --set-fact`.
2. Baseline resolution: valid commit → diff; null → "Full scope (no pinned audit commit)", no
   unaudited count is manufactured; invalid commit → explicit baseline-resolution failure;
   missing/empty `scope_paths` → explicit failure, never a whole-repo scan.
3. Primary diff: `git diff --name-status -M30% -C --find-copies-harder <audited>..<pinned> -- <scope_paths>`,
   local repo only (no fetch). Keep git's similarity score, old and new paths.
4. Rename recovery: for each remaining `A`, `git log --follow` on the new path within the range as a
   secondary signal only. A single candidate → `Renamed (recovered)` with evidence; several or a weak
   match → `Unresolved`. Never silently turn an ambiguous addition into a rename.
5. Classification per file: Net-New / Modified / Deleted / Renamed / Copied / Unresolved.
6. Function ranking (Solidity, AST-backed): parse both sides with
   `solc --stop-after parsing --ast-compact-json` (per file, no import resolution, no build), map
   diff hunks to `FunctionDefinition` source ranges, and rank:
   - P0 net-new external/public entry points
   - P1 modified authorization/state logic (state-variable writes or deletes, `msg.sender`,
     signature recovery, `require`/revert conditions, gate/whitelist checks)
   - P2 modified external interactions (calls, delegatecall, transfers)
   - P3 modified view/pure functions
   - P4 events, docs, cosmetic changes
   Line count is never a risk signal. Each ranked item keeps its signals and its raw hunks.
7. Output: `docs/evidence/audits/<AUDIT_ID>_DELTA.json` (canonical, deterministic: sorted keys and
   stable ordering) plus a short `<AUDIT_ID>_DELTA.md` view. The autopilot proposals line reports
   "N net-new, M modified in scope since <audited_commit>" or "Full scope (no pinned audit commit)".
8. Tests: temporary git repositories, cases T01–T10 (new, modified, moved, moved+expanded
   MidnightAdapter-style, new alongside renamed, unpinned, outside scope, deleted, ambiguous rename,
   repeated run byte-identical).

## Non-goals and anti-goals

- No generated or auto-run fuzz/Halmos tests; targeted Foundry tests stay human-authored.
- No Ollama or any LLM in the ranking path; the output must be deterministic.
- No network access: diffs read the local clone; the existing autopilot fetch step is unchanged.
- Bubblewrap stays the isolation boundary; no Podman.
- No change to target scoring, `bounty_radar`, `mutation_ratchet` (it mutates Rego, not Solidity),
  or Telegram behaviour beyond the one proposals line.

## Constraints

- The autopilot's integrity preflight refuses to run when the engine differs from its last commit,
  so changes land as human-approved commits.
- `scope_last_changed` stays autopilot-measured; `audited_commit` / `audit_report_ref` are human facts.
- solc comes from Foundry's svm cache (`~/.local/share/svm/<version>/solc-<version>`), version chosen
  from the file's pragma; if none fits, function ranking for that file degrades to
  "file-level only" with a stated reason rather than a guess.

## Approaches considered

1. **Git rename detection plus solc parse-only AST (chosen).** Deterministic, no build of the old
   commit, real function boundaries and visibility from the compiler's own parser.
2. Building both commits with Forge and reading full ASTs. Rejected: the old commit needs its own
   submodules (network) and minutes of compilation per target, and gains only resolved references.
3. Regex or brace-matching function boundaries. Rejected: fragile with comments, strings and
   modifiers; fails the "AST-backed" acceptance criterion.

## Decided by the user

The order (delta isolation before anything else), the -M30% rename threshold with copy detection, the
`git log --follow` recovery role, the P0–P4 ranking, null baselines as first-class, the ten tests,
determinism, no LLM, bubblewrap, and human-authored fuzz tests.

## Left to the builder (my calls)

- The delta code lives in a new module `scripts/qf_audit_delta.py`, called from the engine and the
  autopilot, so the engine file stays small.
- Ambiguity threshold: a rename candidate under 50% similarity, or several candidates for one
  path, is `Unresolved`.
- The primary name-status diff runs over the whole repo so that git can pair files moved into scope
  with their old paths outside it. Entries are then filtered to scope by new path (old path for
  deletions). Only in-scope files are read, parsed or ranked, so out-of-scope trees are never
  analysed. Passing `scope_paths` as git pathspecs instead would hide `src/adapters/MidnightAdapter.sol`
  and label the moved adapter Net-New.
- For QF-AUDIT-010, `scope_paths = ["src/adapters/midnight"]`.
- The head side is the goal's `pinned_ref`, not the checkout's HEAD, so runs are reproducible.
- The JSON output contains no timestamps, which keeps T10 byte-identical.
