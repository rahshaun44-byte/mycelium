# Unaudited Delta Isolation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give each audit goal a deterministic, ranked manifest of what changed since its last professional audit.

**Architecture:** A new module `scripts/qf_audit_delta.py` classifies files with git's rename and copy detection plus `git log --follow` recovery, then ranks the changed Solidity functions using solc's parse-only AST. The engine registry gains `scope_paths`. The autopilot gains two human facts (`audited_commit`, `audit_report_ref`), guards the new module, and writes one proposals line per goal.

**Tech Stack:** Python 3.14 (stdlib only), git, solc from Foundry's svm cache (`~/.local/share/svm/<v>/solc-<v>`), pytest.

**Spec:** `docs/superpowers/specs/2026-11-23-unaudited-delta-design.md`

## Global Constraints

- Deterministic: the same repo state gives byte-identical JSON. No timestamps; `json.dumps(..., indent=2, sort_keys=True)`; every list sorted.
- No network. Never `git fetch` from this module. No LLM or Ollama anywhere in the path.
- Rename detection: `-M30%` with `-C --find-copies-harder`. Keep git's similarity score and both paths.
- Ambiguity: a similarity below 50, or several equally good base candidates, means `Unresolved`. Never a silent rename.
- Missing or empty `scope_paths` → `DeltaError("missing scope_paths")`. Never scan the whole repo.
- `audited_commit` null → status `FULL_SCOPE` with the message "Full scope (no pinned audit commit)". No unaudited counts.
- Line count is never a ranking signal.
- No generated or auto-run security tests.

## Review Focus

1. **A pinned ref that doesn't exist locally** (the clone was never fetched to it): expect an explicit `DeltaError`, not an empty manifest. Test in Task 1.
2. **A `.sol` file solc can't parse, or with no installed solc that fits its pragma:** expect a file-level entry with `functions_unavailable: "<reason>"`. Nothing crashes and nothing is guessed. Test in Task 2.
3. **Several contracts in one file sharing a function name, and overloads:** matching key is `(contract, name, param types)`, so overloads never merge. Test in Task 2.
4. **Constructors, fallback and receive (empty `name`):** identified by `kind`. A new external `receive` counts as P0. Test in Task 2.
5. **A file that is renamed and also deleted-and-re-added within the range:** whatever git reports becomes the classification, with evidence. Covered by T03/T04 plus the determinism test T10.

---

### Task 1: File-level classification

**Files:**
- Create: `scripts/qf_audit_delta.py`
- Test: `tests/test_qf_audit_delta.py`

**Interfaces:**
- Produces:
  - `class DeltaError(RuntimeError)`
  - `resolve_baseline(repo: Path, audited_commit: str | None, pinned_ref: str) -> tuple[str | None, str]`. Returns `(base_sha | None, head_sha)` and raises `DeltaError` for an unknown ref or a malformed commit.
  - `@dataclass(frozen=True) class FileChange: status: str; path: str; old_path: str | None; similarity: int | None; content_changed: bool; evidence: str` (`content_changed` is a separate fact: a RENAMED/COPIED file with similarity < 100 has `content_changed=True`; MODIFIED always True; NET_NEW/DELETED True). Status is one of `"NET_NEW","MODIFIED","DELETED","RENAMED","COPIED","UNRESOLVED"`.
  - `classify_files(repo: Path, base: str, head: str, scope_paths: list[str]) -> list[FileChange]`, sorted by `(path, status)`.
  - `in_scope(path: str, scope_paths: list[str]) -> bool`, a component-wise prefix match.

Test fixture: `make_repo(tmp_path) -> Path` and `commit(repo, files: dict[str, str | None], msg) -> str`. A `None` value deletes the file; the function returns the SHA. It uses `git -c user.name=t -c user.email=t@t`.

- [ ] **Step 1: Write the failing tests** (T01–T05, T07–T09 plus the two baseline errors)

```python
def test_T01_new_contract_is_net_new(tmp_path): ...       # add src/A.sol → [FileChange("NET_NEW","src/A.sol",None,None,...)]
def test_T02_modified(tmp_path): ...                       # edit src/A.sol → status MODIFIED
def test_T03_moved_is_renamed(tmp_path): ...               # src/A.sol → src/x/A.sol unchanged → RENAMED, old_path "src/A.sol", similarity 100
def test_T04_moved_and_expanded(tmp_path): ...             # 60-line contract moved into scope and grown to ~90 lines with new functions
                                                           # (MidnightAdapter-style), scope ["src/x"] → RENAMED, old_path set, similarity < 100, content_changed True; never NET_NEW
def test_T05_new_beside_renamed(tmp_path): ...             # move A.sol and add B.sol → exactly one NET_NEW (B.sol)
def test_T07_outside_scope_excluded(tmp_path): ...         # change test/T.sol and lib/L.sol, scope ["src"] → []
def test_T08_deleted(tmp_path): ...                        # delete src/A.sol → DELETED, path "src/A.sol"
def test_T09_ambiguous_rename_unresolved(tmp_path): ...    # identical src/a/A.sol and src/b/A.sol both deleted, one identical src/c/A.sol added
                                                           # → UNRESOLVED; evidence names both candidates
def test_unknown_pinned_ref_raises(tmp_path): ...          # resolve_baseline(repo, None, "deadbeef"*5) → DeltaError
def test_malformed_audited_commit_raises(tmp_path): ...    # audited_commit "xyz" → DeltaError
def test_missing_scope_raises(tmp_path): ...               # classify_files(..., scope_paths=[]) → DeltaError("missing scope_paths")
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `venv/bin/python3 -m pytest -q tests/test_qf_audit_delta.py`
Expected: FAIL with ModuleNotFoundError / ImportError.

- [ ] **Step 3: Implement the Task 1 interfaces in `scripts/qf_audit_delta.py`**

- Run the primary diff repo-wide: `git diff --name-status -z -M30% -C --find-copies-harder base head`.
- Keep an entry when its new path is in scope. For `D`, check the old path.
- `R<n>`/`C<n>` with n ≥ 50 → RENAMED/COPIED. With n < 50 → UNRESOLVED, with evidence `"git similarity <n> < 50"`.
- After an `R`, look for another base path deleted in the same diff with the same blob (`git rev-parse base:<p>`) as the chosen source. If there is one, the entry is UNRESOLVED and the evidence lists every candidate.
- For each remaining `A`, run recovery: `git log --follow -M30% --format= --name-status base..head -- <path>`, and collect `R` sources whose old path exists at `base`.
  - Exactly one source with score ≥ 50 → RENAMED, evidence `"recovered via git log --follow"`.
  - Any other non-empty set → UNRESOLVED.
  - Empty → NET_NEW.
- `M` → MODIFIED.
- Use `subprocess.run([...], check=True, capture_output=True, text=True)` and no shell.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `venv/bin/python3 -m pytest -q tests/test_qf_audit_delta.py`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/qf_audit_delta.py tests/test_qf_audit_delta.py
git commit -m "feat(audit-delta): history-based file classification since the audited commit"
```

### Task 2: AST-backed function ranking

**Files:**
- Modify: `scripts/qf_audit_delta.py`
- Test: `tests/test_qf_audit_delta.py`

**Interfaces:**
- Consumes: `FileChange` and `resolve_baseline` from Task 1.
- Produces:
  - `find_solc(source: str, svm_dir: Path = Path.home()/".local/share/svm") -> Path | None`. It picks the highest installed version satisfying the file's `pragma solidity`. Support `=x.y.z`, `x.y.z`, `^x.y.z`, `>=a <b`; anything else returns None.
  - `parse_functions(source: str, solc: Path) -> list[Fn]` raises `DeltaError` when the parse fails. It runs `solc --stop-after parsing --ast-compact-json <tmpfile>` and keeps the single line starting with `{`.
  - `@dataclass(frozen=True) class Fn: contract: str; name: str; kind: str; params: tuple[str, ...]; visibility: str; mutability: str; start_line: int; end_line: int; node: dict`. The key is `(contract, name or kind, params)`; params come from each parameter's `typeName` source text.
  - `@dataclass(frozen=True) class RankedFn: path: str; contract: str; signature: str; priority: str; change: str; signals: tuple[str, ...]; hunks: tuple[str, ...]`. Priority is `"P0".."P4"`; change is `"NEW"` or `"MODIFIED"`.
  - `rank_file(repo: Path, base: str, head: str, fc: FileChange, solc_finder=find_solc) -> tuple[list[RankedFn], str | None]`. The second value is the `functions_unavailable` reason, or None.

The signals are computed only from AST nodes whose lines intersect the new-side hunk lines from `git diff -U0 -M30% base head -- <old_path or path> <path>`. A hunk with zero new lines anchors at its new-side line.
- `state_write`: an `Assignment`, a `++`/`--`, or `delete` whose leftmost `Identifier` is a state variable of that contract. State variables are `VariableDeclaration` nodes in the `ContractDefinition` with `stateVariable: true`.
- `auth`: `msg.sender`; `ecrecover`; `require`/`revert`/`RevertStatement`; a changed modifier list; any identifier or member matching `(?i)gate|whitelist|admit|authori[sz]|allocator|sentinel|curator|owner`.
- `external_call`: a `FunctionCall` on a `MemberAccess` whose base is itself a `FunctionCall` (an interface cast such as `IX(a).f()`), or whose member is in `{call, delegatecall, staticcall, transfer, send, transferFrom, safeTransfer, safeTransferFrom}`.

Priority:
- NEW with external/public visibility (including `receive`/`fallback`) → P0.
- Otherwise `auth` or `state_write` → P1.
- Otherwise `external_call` → P2.
- Otherwise view/pure → P3.
- Otherwise P4 (events, comments, no signal).

A NET_NEW file has no base side, so all of its functions are NEW. Sort by `(priority, path, contract, signature)`.

- [ ] **Step 1: Write the failing tests**

```python
pytestmark_solc = pytest.mark.skipif(find_solc("pragma solidity ^0.8.0;") is None, reason="no svm solc")
def test_new_external_function_is_P0(tmp_path): ...        # add `function f() external {}` → RankedFn priority "P0", change "NEW"
def test_modified_state_write_is_P1(tmp_path): ...         # change `x = 1` to `x = 2` in an existing internal fn → "P1", "state_write" in signals
def test_modified_msg_sender_check_is_P1(tmp_path): ...    # add `require(msg.sender == owner)` → "P1", "auth" in signals
def test_modified_interface_call_is_P2(tmp_path): ...      # change `IERC20(t).transfer(a, 1)` amount, no auth/state → "P2", "external_call"
def test_modified_view_is_P3(tmp_path): ...                # change a view's return expression → "P3"
def test_event_only_change_is_P4(tmp_path): ...            # change an emitted event argument only → "P4"
def test_line_growth_alone_is_not_risk(tmp_path): ...      # add 40 comment lines inside a fn → "P4"
def test_overloads_ranked_separately(tmp_path): ...        # f(uint) changed, f(address) unchanged → one RankedFn, signature "f(uint256)"
def test_receive_counts_as_P0(tmp_path): ...               # new `receive() external payable {}` → "P0"
def test_unparseable_file_degrades(tmp_path): ...          # syntax error → ([], reason starting with "parse failed")
def test_no_matching_solc_degrades(tmp_path): ...          # pragma 0.4.11 with an empty svm_dir → ([], "no installed solc satisfies ...")
def test_hunks_kept_verbatim(tmp_path): ...                # RankedFn.hunks contains the exact "@@ ... @@" hunk text
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `venv/bin/python3 -m pytest -q tests/test_qf_audit_delta.py -k "P0 or P1 or P2 or P3 or P4 or overload or receive or degrade or hunks or growth"`
Expected: FAIL (names undefined).

- [ ] **Step 3: Implement `find_solc`, `parse_functions`, `rank_file` with the signatures above**

Convert the AST's byte `src` offsets to lines on the UTF-8 encoded source.

- [ ] **Step 4: Run all delta tests and confirm they pass**

Run: `venv/bin/python3 -m pytest -q tests/test_qf_audit_delta.py`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/qf_audit_delta.py tests/test_qf_audit_delta.py
git commit -m "feat(audit-delta): rank changed Solidity functions from solc parse-only ASTs"
```

### Task 3: Manifest, deterministic output, CLI

**Files:**
- Modify: `scripts/qf_audit_delta.py`
- Test: `tests/test_qf_audit_delta.py`

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces:
  - `build_manifest(repo: Path, audit_id: str, audited_commit: str | None, audit_report_ref: str | None, pinned_ref: str, scope_paths: list[str]) -> dict`. Keys: `audit_id, status ("DELTA"|"FULL_SCOPE"), message, base, head, audit_report_ref, scope_paths, counts {net_new, modified, deleted, renamed, copied, unresolved}, files [...], functions [...]`.
    - FULL_SCOPE: `base` is null; `files` lists every in-scope `.sol` file at head as `"IN_SCOPE"`; all functions count as NEW for ranking; `counts` is null; message is exactly `"Full scope (no pinned audit commit)"`.
    - DELTA: message is `"N net-new, M modified in scope since <base[:8]>"`.
  - `write_manifest(manifest: dict, out_dir: Path) -> tuple[Path, Path]` writes `<audit_id>_DELTA.json` (sorted keys, indent 2, trailing newline) and `<audit_id>_DELTA.md`. The Markdown starts with a heading and the message, then a table of P0–P2 functions with path, signature, priority and signals. P3 and P4 are counted, not listed. It ends with "Fuzz targets are written by a human; this file only ranks where to look."
  - CLI: `python3 scripts/qf_audit_delta.py --repo PATH --audit-id ID --pinned-ref REF --scope PATH [--scope PATH] [--audited-commit SHA] [--audit-report-ref TEXT] --out DIR`. Exit 0 on success, 2 on `DeltaError` with the message on stderr.

- [ ] **Step 1: Write the failing tests**

```python
def test_T06_unpinned_is_full_scope(tmp_path): ...    # audited_commit None → status "FULL_SCOPE", message == "Full scope (no pinned audit commit)", counts is None
def test_T10_repeat_run_byte_identical(tmp_path): ... # write_manifest twice into two dirs → both JSON files and both MD files byte-equal
def test_manifest_message_counts(tmp_path): ...       # one new + one modified file → message starts "1 net-new, 1 modified in scope since "
def test_cli_error_exit_code(tmp_path): ...           # no --scope → exit 2 and stderr contains "missing scope_paths"
```

- [ ] **Step 2: Run them and confirm they fail.** `venv/bin/python3 -m pytest -q tests/test_qf_audit_delta.py -k "T06 or T10 or message or cli"` → FAIL.

- [ ] **Step 3: Implement `build_manifest`, `write_manifest`, `main(argv: list[str] | None = None) -> int`.**

- [ ] **Step 4: Run all delta tests and confirm they pass.** `venv/bin/python3 -m pytest -q tests/test_qf_audit_delta.py` → all PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/qf_audit_delta.py tests/test_qf_audit_delta.py
git commit -m "feat(audit-delta): deterministic manifest, markdown view and CLI"
```

### Task 4: Registry, facts, autopilot wiring

**Files:**
- Modify: `scripts/qf_audit_goal_engine.py` (`AuditGoal` dataclass; QF-AUDIT-010 entry)
- Modify: `scripts/qf_audit_autopilot.py` (`HUMAN_FACTS`, `parse_fact`, `GUARDED_FILES`, `ENGINE_TESTS`, `build_proposals`, `main`)
- Test: `tests/test_qf_audit_goal_engine.py`, `tests/test_qf_audit_autopilot.py`

**Interfaces:**
- Consumes: `build_manifest`, `write_manifest`, and `DeltaError` from Task 3, loaded with the autopilot's existing `_load_module`.
- Produces:
  - New fields on `AuditGoal`: `scope_paths: list[str] = field(default_factory=list)`, `audited_commit: str | None = None`, `audit_report_ref: str | None = None`.
  - `HUMAN_FACTS` gains `"audited_commit", "audit_report_ref"`.
    - `parse_fact`: `audited_commit` accepts a 40-hex SHA or `null` (stored as None).
    - `audit_report_ref` accepts any non-empty text or `null`.
  - `GUARDED_FILES` gains `"scripts/qf_audit_delta.py"`.
  - `ENGINE_TESTS` becomes a list that includes `tests/test_qf_audit_delta.py`, and `integrity_problems` passes all of them to pytest.
  - In `main`, after facts are merged, each goal with a local git repo and non-empty `scope_paths` gets `build_manifest` (head = `pinned_ref`). Unless `--dry-run`, the result is written to `docs/evidence/audits/`.
  - `build_proposals(..., deltas: dict[str, str])` appends `- **<id>** delta: <manifest message>`, or `- **<id>** delta failed: <DeltaError>`.

- [ ] **Step 1: Write the failing tests**

```python
# test_qf_audit_autopilot.py
@pytest.mark.parametrize("kv,expected", [("audited_commit=" + "a"*40, "a"*40), ("audited_commit=null", None),
                                         ("audit_report_ref=audits/x.pdf", "audits/x.pdf")])
def test_audit_baseline_facts_are_human_settable(kv, expected): ...
@pytest.mark.parametrize("kv", ["audited_commit=abc", "audit_report_ref="])
def test_bad_baseline_facts_rejected(kv): ...                       # ValueError
def test_delta_module_is_guarded(): ...                             # "scripts/qf_audit_delta.py" in ap.GUARDED_FILES
def test_proposals_include_delta_line(): ...                        # build_proposals(..., deltas={"QF-AUDIT-010": "2 net-new, 1 modified in scope since 6476e9d9"})
                                                                    # contains "- **QF-AUDIT-010** delta: 2 net-new, 1 modified in scope since 6476e9d9"
# test_qf_audit_goal_engine.py
def test_goal_defaults_have_no_scope_and_null_baseline(): ...       # _goal().scope_paths == [] and .audited_commit is None
```

- [ ] **Step 2: Run them and confirm they fail.** `venv/bin/python3 -m pytest -q tests/test_qf_audit_autopilot.py tests/test_qf_audit_goal_engine.py` → the new tests FAIL.

- [ ] **Step 3: Implement the interfaces above. In QF-AUDIT-010 set `scope_paths=["src/adapters/midnight"]`.**

- [ ] **Step 4: Run every pipeline test and confirm they pass.** `venv/bin/python3 -m pytest -q tests/test_qf_audit_delta.py tests/test_qf_audit_autopilot.py tests/test_qf_audit_goal_engine.py` → all PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/qf_audit_goal_engine.py scripts/qf_audit_autopilot.py tests/test_qf_audit_goal_engine.py tests/test_qf_audit_autopilot.py
git commit -m "feat(audit): scope_paths, audited-commit facts and delta proposals in the autopilot"
```

### Task 5: The Morpho manifest (deliverable)

**Files:**
- Create (generated): `docs/evidence/audits/QF-AUDIT-010_DELTA.json`, `docs/evidence/audits/QF-AUDIT-010_DELTA.md`

- [ ] **Step 1: Record the baseline facts (the human facts come from the audit PDFs, verified 2026-11-23)**

Run: `venv/bin/python3 scripts/qf_audit_autopilot.py --set-fact QF-AUDIT-010 audited_commit=6476e9d91245b0934377ef09edd201f6bf0e46ec audit_report_ref=audits/2026-10-12-midnight-adapter-cantina-draft.pdf`
Expected: `facts recorded for QF-AUDIT-010: ['audit_report_ref', 'audited_commit']`

- [ ] **Step 2: Generate it with the autopilot dry run first, then the real run**

Run: `venv/bin/python3 scripts/qf_audit_autopilot.py --dry-run | grep "QF-AUDIT-010\*\* delta"`
Expected: a line reading `delta: N net-new, M modified in scope since 6476e9d9`, where IKRCompatibleEnterGate, WhitelistEnterSubGate and both gate factories are NET_NEW, and MidnightAdapter.sol is either RENAMED with `old_path == "src/adapters/MidnightAdapter.sol"` and `content_changed == True`, or UNRESOLVED with that path named in its evidence. Any other result fails Task 5: a false Net-New is worse than an honest Unresolved.

Then run `venv/bin/python3 scripts/qf_audit_autopilot.py`. Both files are written.

- [ ] **Step 3: Spot-check by hand.** Open the `.md`. Its P0 rows must include the gates' external functions (`admit`, `unadmit`, `setIsWhitelistedWithSig`). Run it a second time; `git diff --stat` must show no change.

- [ ] **Step 4: Commit.** `git add docs/evidence/audits/QF-AUDIT-010_DELTA.* && git commit -m "evidence(audit): QF-AUDIT-010 unaudited delta manifest"`. This file must not go to `mycelium-public` while the contest runs (Cantina confidentiality).
