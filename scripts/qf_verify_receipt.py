#!/usr/bin/env python3
"""
scripts/qf_verify_receipt.py — QuantumFlex SHA-256 PR Verification Handle (`qf-verify`)

Generates the standardized QuantumFlex PR Verification Receipt with a deterministic
SHA-256 patch handle over an isolated target worktree (`git diff HEAD`) and optional
fail-closed `ASTGuard` static integrity verification on new/modified test files.

Invariants:
- Git access is read-only (`git diff`, `git rev-parse`); never runs `git commit`, `git push`
  or `gh pr create`.
- Test Status is derived ONLY from a test command this script executes itself (`--test-cmd`):
  real exit code, parsed counts, stdout/stderr SHA-256. Manually supplied summaries are
  rejected. PASS requires exit 0, >=1 observed passing test and 0 failures/errors.
- The patch digest binds the upstream commit, `git diff`, and every untracked non-ignored file
  (tool caches excluded); it must be unchanged after the test run. Keep receipts/evidence outside
  the target repo.
- The git/gh refusal for `--test-cmd` is a best-effort tripwire, not a sandbox.
- `--test-cmd` executes the target repository's code, so run it only in an isolated worktree.
  A receipt cannot defend against a target repo that deliberately forges its own runner output.
- Keeps Core QuantumFlex (`Baseline 1.0` / `v3.6.3`) completely frozen.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

OPERATOR_HANDLE = "@rahshaun44-byte"
OPERATOR_LABEL = "QuantumFlex Deterministic Verification"

FULL_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
RECEIPT_HANDLE_RE = re.compile(r"`(qf-verify:[0-9a-f]{16})`")
RECEIPT_SHA256_RE = re.compile(r"`sha256:([0-9a-f]{64})`")
RECEIPT_UPSTREAM_COMMIT_RE = re.compile(r"upstream\s+`([0-9a-f]{40})`")
RECEIPT_EVIDENCE_RE = re.compile(r"`evidence-sha256:([0-9a-f]{64})`")
EVIDENCE_SCHEMA = "qf-verify-evidence/3"
RECEIPT_OUTPUTS_RE = re.compile(r"^- \*\*Run Outputs:\*\* .*?: `(\[.*\])`$", re.MULTILINE)
SIGNATURE_SCHEMA = "qf-verify-evidence-sig/1"
# Domain separation: a qf-verify evidence signature can't be replayed as any other signed object.
SIGNATURE_CONTEXT = b"qf-verify-evidence-sig/1\n"

STATIC_RECEIPT_TEMPLATE = f"""### Verification Receipt (`qf-verify`)
- **Operator:** `{OPERATOR_HANDLE}` ({OPERATOR_LABEL})
- **Scope:** template only — nothing has been run or checked
- **ASTGuard Check:** `NOT RUN` — template only
- **Test Status:** `NOT_VERIFIED` — template only; generate a real receipt with `--test-cmd`
- **Human Review:** PENDING
- **AI Assistance Disclosure:** Local/gated synthesis used for draft patch; NOT verified by a passing test run"""


def _run_git_readonly(repo_path: Path, args: list[str]) -> tuple[int, str, str]:
    """Executes strictly read-only git inspection commands."""
    allowed_subcommands = {"rev-parse", "diff", "status", "ls-files"}
    if not args or args[0] not in allowed_subcommands:
        raise ValueError(f"Disallowed git subcommand for read-only receipt generator: {args!r}")

    proc = subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


# Tool caches that never change what code runs. Selection flags that DO read .pytest_cache
# (--lf, --ff, --sw, --nf) are refused as test commands, so its content stays irrelevant.
_UNBOUND_TOOL_CACHES = {".pytest_cache", ".mypy_cache", ".ruff_cache"}
# A file the test run creates with one of these suffixes could be imported by a later run, so it
# can never be treated as a mere "run output".
SOURCE_SUFFIXES = (".py", ".pyc", ".pyo", ".pth", ".so", ".pyd")


def _is_unbound_cache(rel: str) -> bool:
    parts = Path(rel).parts
    if any(part in _UNBOUND_TOOL_CACHES for part in parts):
        return True
    # PEP 3147: Python only uses __pycache__/*.pyc when the matching source exists, so these are
    # derived from bound sources. A sourceless top-level .pyc IS importable and stays bound.
    return "__pycache__" in parts[:-1] and rel.endswith(".pyc")


def _is_source_path(rel: str) -> bool:
    return rel.endswith(SOURCE_SUFFIXES) and not _is_unbound_cache(rel)


def _list_untracked(repo_path: Path) -> list[str]:
    """Untracked, non-ignored paths using ONLY the repo's own .gitignore files. Machine-local
    rules (.git/info/exclude, core.excludesFile) are deliberately not applied: they aren't part
    of the patch, so they must not decide what is bound."""
    rc, out, err = _run_git_readonly(
        repo_path, ["ls-files", "--others", "--exclude-per-directory=.gitignore", "-z"]
    )
    if rc != 0:
        raise RuntimeError(f"Unable to list untracked files in {repo_path}: {err.strip()}")
    return sorted(p for p in out.split("\0") if p)


def untracked_file_digests(
    repo_path: Path, exclude: frozenset[str] = frozenset()
) -> list[tuple[str, str]]:
    """Sorted (path, sha256) for untracked, non-ignored files, minus unbound caches and any
    `exclude` paths (recorded run outputs). Symlinks are bound by their target, not followed."""
    result: list[tuple[str, str]] = []
    for rel in _list_untracked(repo_path):
        if _is_unbound_cache(rel) or rel in exclude:
            continue
        path = repo_path / rel
        if path.is_symlink():
            data = ("symlink:" + os.readlink(path)).encode("utf-8")
        elif path.is_file():
            data = path.read_bytes()
        else:
            continue
        result.append((rel, hashlib.sha256(data).hexdigest()))
    return result


def compute_patch_sha256(
    repo_path: Path, base_ref: str = "HEAD", exclude_untracked: frozenset[str] = frozenset()
) -> dict[str, object]:
    """
    Computes deterministic SHA-256 digest of normalized `git diff <base_ref>`
    cryptographically bound to the exact full 40-char upstream commit SHA.
    """
    rc_head, head_out, head_err = _run_git_readonly(
        repo_path, ["rev-parse", "--verify", f"{base_ref}^{{commit}}"]
    )
    if rc_head != 0:
        raise RuntimeError(f"Unable to resolve {base_ref} in {repo_path}: {head_err.strip()}")

    full_commit = head_out.strip().lower()
    if not FULL_COMMIT_SHA_RE.match(full_commit):
        raise RuntimeError(f"Resolved base ref {base_ref} is not a 40-char commit SHA: {full_commit!r}")

    rc_diff, diff_out, diff_err = _run_git_readonly(
        repo_path, ["diff", "--no-color", "--no-ext-diff", base_ref]
    )
    if rc_diff != 0:
        raise RuntimeError(f"Unable to compute git diff in {repo_path}: {diff_err.strip()}")

    rc_stat, stat_out, _ = _run_git_readonly(repo_path, ["diff", "--numstat", base_ref])
    changed_files = (
        len([line for line in stat_out.splitlines() if line.strip()]) if rc_stat == 0 else 0
    )

    normalized = diff_out.replace("\r\n", "\n").encode("utf-8")
    diff_digest = hashlib.sha256(normalized).hexdigest()
    bound_payload = f"upstream-commit:{full_commit}\n".encode("utf-8") + normalized

    # New files (often the tests that produced the PASS) are untracked, so `git diff` misses
    # them. Bind each untracked, non-ignored file by path + content hash.
    untracked = untracked_file_digests(repo_path, exclude=exclude_untracked)
    for rel, file_sha in untracked:
        bound_payload += f"untracked:{rel}\nsha256:{file_sha}\n".encode("utf-8")
    digest = hashlib.sha256(bound_payload).hexdigest()
    return {
        "base_commit": full_commit[:7],
        "upstream_commit": full_commit,
        "diff_bytes": len(normalized),
        "changed_files": changed_files + len(untracked),
        "untracked_files": [rel for rel, _ in untracked],
        "diff_sha256": diff_digest,
        "sha256": digest,
        "handle": f"qf-verify:{digest[:16]}",
    }


def validate_run_outputs(paths: object) -> frozenset[str]:
    """Run-output paths from a receipt or evidence file (untrusted). Rejects anything that
    could hide code: absolute or parent paths, and source-like suffixes."""
    if not isinstance(paths, list) or not all(isinstance(x, str) and x for x in paths):
        raise ValueError("run outputs must be a list of non-empty path strings")
    for rel in paths:
        if rel.startswith("/") or ".." in Path(rel).parts or "\n" in rel or "`" in rel:
            raise ValueError(f"run output path not allowed: {rel!r}")
        if _is_source_path(rel):
            raise ValueError(f"run output {rel!r} is a source file and can't be left unbound")
    return frozenset(paths)


def receipt_run_outputs(receipt_text: str) -> frozenset[str]:
    m = RECEIPT_OUTPUTS_RE.search(receipt_text)
    if not m:
        return frozenset()
    try:
        return validate_run_outputs(json.loads(m.group(1)))
    except json.JSONDecodeError as exc:
        raise ValueError(f"receipt Run Outputs list is malformed: {exc}") from None


def tree_after_run(
    repo_path: Path,
    base_ref: str,
    bound_sha256: str,
    before: dict[str, str],
    already_unbound: frozenset[str] = frozenset(),
) -> tuple[bool, str, list[dict[str, str]]]:
    """After a test run: every pre-existing file (tracked or untracked) must be unchanged; new
    files are allowed only as non-source run outputs. Returns (ok, message, new outputs)."""
    after = dict(untracked_file_digests(repo_path, exclude=already_unbound))
    created = sorted(set(after) - set(before))
    sources = [rel for rel in created if _is_source_path(rel)]
    if sources:
        return False, f"the test run created source file(s) {sources}; they could change later runs", []
    meta = compute_patch_sha256(repo_path, base_ref=base_ref, exclude_untracked=already_unbound | frozenset(created))
    if meta["sha256"] != bound_sha256:
        return False, (
            "the test command modified the worktree (patch digest changed); "
            "the code tested is not the code bound"
        ), []
    return True, f"{len(created)} new file(s) recorded as run outputs", [
        {"path": rel, "sha256": after[rel]} for rel in created
    ]


def verify_receipt_binding(
    receipt_text: str,
    repo_path: Path,
    base_ref: str = "HEAD",
) -> tuple[bool, str]:
    """
    Verifies an existing `qf-verify` receipt against `repo_path` at `base_ref`.
    Fail-closed: rejects receipts missing an exact 40-char upstream commit SHA,
    generated against a different repository revision, or with a mismatched diff digest.
    """
    upstream_match = RECEIPT_UPSTREAM_COMMIT_RE.search(receipt_text)
    if not upstream_match:
        return (
            False,
            "MISSING_UPSTREAM_COMMIT: Receipt is not bound to an exact 40-char upstream commit SHA.",
        )

    handle_match = RECEIPT_HANDLE_RE.search(receipt_text)
    sha_match = RECEIPT_SHA256_RE.search(receipt_text)
    if not handle_match or not sha_match:
        return (
            False,
            "MALFORMED_RECEIPT: Receipt is missing a valid `qf-verify` handle or `sha256` digest.",
        )

    receipt_upstream = upstream_match.group(1).lower()
    receipt_handle = handle_match.group(1).lower()
    receipt_sha = sha_match.group(1).lower()

    try:
        outputs = receipt_run_outputs(receipt_text)
    except ValueError as exc:
        return False, f"MALFORMED_RECEIPT: {exc}"
    live_meta = compute_patch_sha256(repo_path, base_ref=base_ref, exclude_untracked=outputs)
    live_upstream = str(live_meta["upstream_commit"]).lower()
    if receipt_upstream != live_upstream:
        return (
            False,
            f"UPSTREAM_COMMIT_MISMATCH: Receipt bound to upstream commit {receipt_upstream}, "
            f"but repository {base_ref} is at {live_upstream}.",
        )

    live_sha = str(live_meta["sha256"]).lower()
    live_handle = str(live_meta["handle"]).lower()
    if receipt_sha != live_sha or receipt_handle != live_handle:
        return (
            False,
            f"PATCH_DIGEST_MISMATCH: Receipt handle {receipt_handle} does not match current "
            f"worktree diff on upstream commit {live_upstream} ({live_handle}).",
        )

    return (
        True,
        f"VERIFIED: {live_handle} bound to exact upstream commit {live_upstream}",
    )


def verify_test_files_with_ast_guard(
    test_files: list[Path],
    target_component: str,
) -> list[dict[str, str | int | bool]]:
    """Runs frozen QuantumFlex `ASTGuard` read-only over target test files."""
    from mcp_layer.ast_guard import ASTGuard

    guard = ASTGuard()
    results: list[dict[str, str | int | bool]] = []
    for path in test_files:
        source = path.read_text(encoding="utf-8")
        verdict = guard.validate_test_code(source, target_component_name=target_component)
        results.append(
            {
                "file": str(path),
                "valid": verdict.valid,
                "test_count": verdict.test_function_count,
                "violation": verdict.violation_type or "",
                "reason": verdict.reason,
            }
        )
    return results


# ── Test execution (the receipt only reports what it actually ran) ────────────

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_ERROR = "ERROR"
STATUS_INCOMPLETE = "INCOMPLETE"
STATUS_NOT_VERIFIED = "NOT_VERIFIED"

DEFAULT_TEST_TIMEOUT_S = 1800.0

# "12 passed", "1 failed", "3 errors", "2 skipped" (pytest); "4 passed; 0 failed; 1 skipped" (forge)
_COUNT_RE = re.compile(
    r"\b(\d+)\s+(?:tests?\s+)?(passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b",
    re.IGNORECASE,
)
# Commands that could publish or mutate history are never run as a "test command". This is a
# best-effort tripwire (wrappers like `env git …` or `sh -c 'gh …'` are caught too), NOT a
# sandbox: the real protection is running qf-verify in an isolated worktree with no credentials.
_REFUSED_TEST_EXECUTABLES = {"git", "gh"}
# Programs that run another program given later in argv.
_COMMAND_WRAPPERS = {
    "env", "nice", "nohup", "time", "timeout", "stdbuf", "command", "exec", "xargs", "sudo",
    "doas", "ionice", "setsid", "chrt", "taskset",
}
_SHELLS = {"sh", "bash", "dash", "zsh", "ksh", "fish"}
# git/gh at a command position inside a `-c` script: start, after ; & | ( ` { ! $( or newline,
# optionally after VAR=val assignments, `env`, or a path prefix.
_SHELL_GIT_RE = re.compile(
    r"(?:^|[;&|(`{!\n]|\$\()\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*(?:env\s+(?:\S+=\S*\s+)*)?"
    r"(?:\S*/)?(?:git|gh)(?=$|[\s;&|)`])"
)
# These make pytest choose tests from .pytest_cache, which is not bound into the digest.
_CACHE_SELECTION_FLAGS = {
    "--lf", "--last-failed", "--ff", "--failed-first", "--nf", "--new-first",
    "--sw", "--stepwise", "--sw-skip", "--stepwise-skip",
}
_WRAPPER_ARG_RE = re.compile(r"[\d.]+[smhd]?")


def _refuse_publishing_commands(test_argv: list[str]) -> None:
    """Best-effort tripwire: refuses git/gh as the command (directly, behind wrappers like
    `env`/`nice`, or at a command position in `sh -c`), and cache-dependent test selection.
    It does not parse every language (e.g. `python -c "os.system('git push')"`)."""
    for token in test_argv:
        if token.split("=", 1)[0] in _CACHE_SELECTION_FLAGS:
            raise ValueError(f"refusing {token}: test selection depends on the unbound pytest cache")
    i = 0
    while i < len(test_argv):
        name = Path(test_argv[i]).name
        if name in _REFUSED_TEST_EXECUTABLES:
            raise ValueError(f"refusing to run a test command that invokes git/gh: {test_argv[i]!r}")
        if name in _SHELLS:
            for j in range(i + 1, len(test_argv)):
                flag = test_argv[j]
                if flag.startswith("-") and not flag.startswith("--") and "c" in flag[1:]:
                    script = test_argv[j + 1] if j + 1 < len(test_argv) else ""
                    if _SHELL_GIT_RE.search(script):
                        raise ValueError(f"refusing to run a test command that invokes git/gh: {script!r}")
                    break
            return
        if name in _COMMAND_WRAPPERS:
            i += 1
            while i < len(test_argv) and (
                test_argv[i].startswith("-") or "=" in test_argv[i] or _WRAPPER_ARG_RE.fullmatch(test_argv[i])
            ):
                i += 1
            continue
        return


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _final_summary_line(text: str) -> str | None:
    for line in reversed(_ANSI_RE.sub("", text).splitlines()):
        if _COUNT_RE.search(line):
            return line
    return None


def parse_test_counts(stdout: str, stderr: str = "") -> dict[str, int]:
    """Counts from the runner's FINAL summary line only (pytest and forge both print it last):
    the last matching line of stdout, or of stderr if stdout has none. Counts in captured test
    output or earlier log lines are ignored, and stderr can't override stdout's summary."""
    line = _final_summary_line(stdout) or _final_summary_line(stderr) or ""
    found: dict[str, int] = {}
    for number, kind in _COUNT_RE.findall(line):
        kind = kind.lower()
        found["errors" if kind in ("error", "errors") else kind] = int(number)
    return {
        "passed": found.get("passed", 0),
        # A non-strict xpass doesn't fail pytest; a strict one is already reported as "failed".
        "failed": found.get("failed", 0),
        "errors": found.get("errors", 0),
        "skipped": found.get("skipped", 0) + found.get("xfailed", 0) + found.get("deselected", 0),
    }


def classify_test_run(
    exit_code: int | None,
    counts: dict[str, int],
    timed_out: bool = False,
    launch_error: str | None = None,
) -> tuple[str, str]:
    """Fail-closed status. PASS requires a clean exit AND at least one observed passing test
    AND zero observed failures/errors. Anything else is not a pass."""
    if launch_error is not None:
        return STATUS_ERROR, f"test command could not be started: {launch_error}"
    if timed_out:
        return STATUS_INCOMPLETE, "test command timed out and was killed"
    if exit_code is None:
        return STATUS_ERROR, "test command produced no exit status"
    if exit_code < 0:
        return STATUS_ERROR, f"test command killed by signal {-exit_code}"
    if counts["failed"] or counts["errors"]:
        return STATUS_FAIL, (
            f"exit {exit_code}; {counts['failed']} failed, {counts['errors']} error(s)"
        )
    if exit_code == 5:  # pytest: no tests collected
        return STATUS_NOT_VERIFIED, "exit 5: no tests were collected"
    if exit_code != 0:
        return STATUS_ERROR, f"exit {exit_code} with no failing test reported (runner crashed or usage error)"
    if counts["passed"] <= 0:
        return STATUS_NOT_VERIFIED, "exit 0 but no passing tests were observed in the output"
    return STATUS_PASS, f"exit 0; {counts['passed']} passed, {counts['skipped']} skipped"


def _tool_versions() -> dict[str, str]:
    versions = {
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    try:
        proc = subprocess.run(["git", "--version"], capture_output=True, text=True, check=False, timeout=10)
        versions["git"] = proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        versions["git"] = "unavailable"
    return versions


def _wait_unreaped(proc: subprocess.Popen, timeout_s: float) -> tuple[bool, bool]:
    """Polls until the child exits or the timeout passes. Returns (exited, reaped). With
    os.waitid(WNOWAIT) the exited child stays a zombie (not reaped); without it, poll() reaps."""
    deadline = time.monotonic() + timeout_s
    can_peek = hasattr(os, "waitid") and hasattr(os, "WNOWAIT")
    while True:
        if can_peek:
            try:
                if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                    return True, False
            except ChildProcessError:
                return True, True
        elif proc.poll() is not None:
            return True, True
        if time.monotonic() >= deadline:
            return False, False
        time.sleep(0.05)


def run_test_command(
    test_argv: list[str],
    repo_path: Path,
    timeout_s: float = DEFAULT_TEST_TIMEOUT_S,
) -> dict[str, object]:
    """Runs the test command (no shell) in `repo_path` and records what really happened.
    The command executes the target repository's code — run it only in an isolated worktree."""
    if not test_argv:
        raise ValueError("empty test command")
    _refuse_publishing_commands(test_argv)

    started = datetime.now(timezone.utc)
    t0 = time.monotonic()
    exit_code: int | None = None
    stdout = stderr = ""
    timed_out = False
    launch_error: str | None = None
    # Output goes to temp files, not pipes: a background process the tests leave behind (even
    # one that escaped the process group) can then never block us waiting for pipe EOF.
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        try:
            proc = subprocess.Popen(
                test_argv,
                cwd=str(repo_path),
                stdin=subprocess.DEVNULL,
                stdout=out_f,
                stderr=err_f,
                start_new_session=True,  # own process group, so we can kill what it leaves behind
            )
        except OSError as exc:
            launch_error = f"{type(exc).__name__}: {exc}"
        else:
            # Wait for exit WITHOUT reaping the leader, so its PID (= the process-group id) can't
            # be reused before we kill the group's leftovers.
            exited, reaped = _wait_unreaped(proc, timeout_s)
            timed_out = not exited
            if not reaped:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            try:
                exit_code = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                exit_code = None
        out_f.seek(0)
        err_f.seek(0)
        stdout = out_f.read().decode("utf-8", errors="replace")
        stderr = err_f.read().decode("utf-8", errors="replace")
    duration = time.monotonic() - t0

    counts = parse_test_counts(stdout, stderr)
    status, reason = classify_test_run(exit_code, counts, timed_out=timed_out, launch_error=launch_error)
    return {
        "status": status,
        "reason": reason,
        "command": list(test_argv),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "timeout_s": timeout_s,
        "counts": counts,
        "duration_s": round(duration, 3),
        "started_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stdout_sha256": hashlib.sha256(stdout.encode("utf-8")).hexdigest(),
        "stderr_sha256": hashlib.sha256(stderr.encode("utf-8")).hexdigest(),
        "launch_error": launch_error,
        # Full output is kept so a second party can recompute the hashes, counts and status.
        "stdout": stdout,
        "stderr": stderr,
        "tool_versions": _tool_versions(),
    }


def receipt_test_lines(test_run: dict[str, object] | None) -> tuple[str, str | None]:
    """The receipt's Test Status line and (if a run happened) Test Evidence line. Used both to
    render receipts and to check that a published receipt still says what its evidence says."""
    if test_run is None:
        return f"- **Test Status:** `{STATUS_NOT_VERIFIED}` — no test command was executed for this receipt", None
    counts = test_run["counts"]
    versions = test_run["tool_versions"]
    command = test_run["command"]
    if not isinstance(counts, dict) or not isinstance(versions, dict) or not isinstance(command, list):
        raise TypeError("test run has malformed counts, tool_versions or command")
    status_line = (
        f"- **Test Status:** `{test_run['status']}` — {test_run['reason']} "
        f"(`{counts['passed']}` passed, `{counts['failed']}` failed, "
        f"`{counts['errors']}` error(s), `{counts['skipped']}` skipped)"
    )
    cmd = " ".join(shlex.quote(str(a)) for a in command)
    evidence_line = (
        f"- **Test Evidence:** command `{cmd}` | exit `{test_run['exit_code']}` | `{test_run['duration_s']}s` | "
        f"started `{test_run['started_utc']}` | stdout `sha256:{test_run['stdout_sha256']}` | "
        f"stderr `sha256:{test_run['stderr_sha256']}` | python `{versions['python']}` | "
        f"`{versions['platform']}` | `{versions['git']}`"
    )
    return status_line, evidence_line


def evidence_claim_line(evidence_sha256: str | None, signer_key_id: str | None) -> str:
    if not evidence_sha256:
        return "  - Evidence integrity: `NONE` — no evidence file written (use `--evidence-out`)"
    if signer_key_id:
        return (
            f"  - Evidence integrity: `evidence-sha256:{evidence_sha256}` `SIGNED` (Ed25519 key "
            f"`{signer_key_id}`) — re-check with `--verify-evidence <file> --trusted-pubkey <key>`"
        )
    return (
        f"  - Evidence integrity: `evidence-sha256:{evidence_sha256}` `UNSIGNED` — re-check with "
        "`--verify-evidence <file>`"
    )


def run_outputs_line(run_outputs: list[str]) -> str | None:
    if not run_outputs:
        return None
    return (
        f"- **Run Outputs:** `{len(run_outputs)}` new file(s) created by the test run, recorded but "
        f"not bound: `{json.dumps(sorted(run_outputs))}`"
    )


def render_receipt(
    patch_meta: dict[str, object],
    test_run: dict[str, object] | None = None,
    ast_guard_results: list[dict[str, str | int | bool]] | None = None,
    human_reviewed: bool = False,
    evidence_sha256: str | None = None,
    signer_key_id: str | None = None,
    run_outputs: list[str] | None = None,
) -> str:
    """Formats the standardized Verification Receipt (`qf-verify`) Markdown block.
    Test Status comes only from `test_run` (a command this script executed itself)."""
    timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    test_status_line, test_evidence_line = receipt_test_lines(test_run)
    verified = test_run is not None and test_run["status"] == STATUS_PASS

    if ast_guard_results:
        total_tests = sum(int(item["test_count"]) for item in ast_guard_results)
        ast_note = f"PASS (`{len(ast_guard_results)}` test file(s), `{total_tests}` test(s), `0` oracle contamination)"
    else:
        ast_note = "Run with `--test-file <path> --target <Component>` to attach file-level `ASTGuard` verdict"

    review_line = (
        "Diff manually inspected and verified prior to submission"
        if human_reviewed
        else "PENDING — inspect `git diff` manually, then re-run with `--human-reviewed` before pasting into PR"
    )

    upstream_commit = str(patch_meta.get("upstream_commit") or patch_meta["base_commit"])

    lines = [
        "### Verification Receipt (`qf-verify`)",
        f"- **Operator:** `{OPERATOR_HANDLE}` ({OPERATOR_LABEL})",
        (
            f"- **Patch Handle:** `{patch_meta['handle']}` (`sha256:{patch_meta['sha256']}` | "
            f"upstream `{upstream_commit}` | `{patch_meta['changed_files']}` file(s) | `{timestamp_utc}`)"
        ),
        "- **Scope:** Local isolated worktree (test command executed by `qf-verify` + optional `ASTGuard` static check)",
        f"- **ASTGuard Check:** {ast_note}",
        test_status_line,
    ]
    if test_evidence_line is not None:
        lines.append(test_evidence_line)
    outputs_line = run_outputs_line(run_outputs or [])
    if outputs_line is not None:
        lines.append(outputs_line)
    lines.append(f"- **Human Review:** {review_line}")
    # Separate claims, so one PASS never stands in for things that were not checked.
    execution_claim = (
        f"`{STATUS_NOT_VERIFIED}` — no test command executed"
        if test_run is None
        else f"`{test_run['status']}` — executed by `qf-verify` on the operator's machine"
    )
    lines.extend(
        [
            "- **Claims:**",
            "  - Source revision: `BOUND` — patch handle tied to the upstream commit above; re-check with `--verify-receipt`",
            f"  - Test execution: {execution_claim}",
            evidence_claim_line(evidence_sha256, signer_key_id),
            "  - Independent verification: `NOT_DONE` — only a second party running "
            "`--verify-evidence <file> --rerun --test-cmd <cmd>` on their own machine can establish this",
            "  - Human review: "
            + ("`SELF_DECLARED` by the operator" if human_reviewed else "`PENDING`"),
        ]
    )
    lines.append(
        "- **AI Assistance Disclosure:** Local/gated synthesis used for draft patch; "
        + (
            "test command executed and passed (see Test Evidence)"
            if verified
            else "NOT verified by a passing test run"
        )
    )
    return "\n".join(lines)


def verify_evidence(
    evidence_bytes: bytes,
    repo_path: Path,
    rerun: bool = False,
    timeout_s: float = DEFAULT_TEST_TIMEOUT_S,
    receipt_text: str | None = None,
    verifier_test_argv: list[str] | None = None,
    signature_bytes: bytes | None = None,
    trusted_raw_pub: bytes | None = None,
    base_ref: str = "HEAD",
) -> tuple[bool, list[str]]:
    """Re-checks an evidence record without trusting any field it contains.
    ok is True only if every check passes AND the re-derived test status is PASS."""
    checks: list[tuple[bool, str]] = []

    def check(ok: bool, label: str) -> bool:
        checks.append((ok, label))
        return ok

    notes: list[str] = []

    def done() -> tuple[bool, list[str]]:
        lines = [f"[{'OK' if ok else 'FAIL'}] {label}" for ok, label in checks]
        return all(ok for ok, _ in checks), lines + notes

    file_sha = hashlib.sha256(evidence_bytes).hexdigest()
    verified_key_id: str | None = None
    if trusted_raw_pub is not None:
        # A pinned key makes the signature mandatory.
        if signature_bytes is None:
            check(False, "evidence signature present (required because a trusted key was pinned)")
        else:
            sig_ok, sig_msg = verify_evidence_signature(evidence_bytes, signature_bytes, trusted_raw_pub)
            if check(sig_ok, sig_msg):
                verified_key_id = key_id_for(trusted_raw_pub)
    else:
        notes.append(
            "[NOTE] signature not checked: no --trusted-pubkey pinned, so this file is only "
            "self-consistent (anyone could have rewritten it)"
        )
    try:
        record = json.loads(evidence_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        check(False, f"evidence file is not valid JSON: {exc}")
        return done()
    if not check(isinstance(record, dict) and record.get("schema") == EVIDENCE_SCHEMA,
                 f"schema is {EVIDENCE_SCHEMA}"):
        return done()

    try:
        outputs = validate_run_outputs([o["path"] for o in record.get("run_outputs", [])])
    except (ValueError, TypeError, KeyError) as exc:
        check(False, f"recorded run outputs are acceptable: {exc}")
        return done()

    if receipt_text is not None:
        m = RECEIPT_EVIDENCE_RE.search(receipt_text)
        check(bool(m) and m.group(1) == file_sha,
              f"receipt names this evidence file (evidence-sha256:{file_sha[:16]}…)")
        # The receipt's SIGNED/UNSIGNED claim must match what was actually verified here.
        claim = next((ln for ln in receipt_text.splitlines() if ln.startswith("  - Evidence integrity:")), None)
        allowed = {evidence_claim_line(file_sha, None)}
        if verified_key_id:
            allowed.add(evidence_claim_line(file_sha, verified_key_id))
        check(
            claim in allowed,
            "receipt evidence-integrity claim matches what was verified"
            + ("" if verified_key_id else " (a SIGNED claim needs --trusted-pubkey to be confirmed)"),
        )
        expected_outputs = run_outputs_line(sorted(outputs))
        have_outputs = [ln for ln in receipt_text.splitlines() if ln.startswith("- **Run Outputs:**")]
        check(
            have_outputs == ([expected_outputs] if expected_outputs else []),
            "receipt Run Outputs line matches the evidence",
        )
        try:
            bound, msg = verify_receipt_binding(receipt_text, repo_path, base_ref=base_ref)
        except RuntimeError as exc:
            bound, msg = False, str(exc)
        check(bound, f"receipt binding: {msg}")

    # Source revision: the VERIFIER's --base (never a ref named by the evidence file) must
    # resolve to the recorded commit, with the recorded diff and untracked files.
    patch = record.get("patch") or {}
    try:
        live = compute_patch_sha256(repo_path, base_ref=base_ref, exclude_untracked=outputs)
    except RuntimeError as exc:
        check(False, f"source revision: {exc}")
    else:
        check(live["upstream_commit"] == patch.get("upstream_commit"),
              f"source revision: repo is at recorded commit {str(patch.get('upstream_commit'))[:12]}")
        check(live["sha256"] == patch.get("sha256"), "source revision: working-tree diff matches recorded patch digest")

    run = record.get("test_run")
    if not check(isinstance(run, dict), "evidence contains a test run"):
        return done()
    stdout = run.get("stdout")
    stderr = run.get("stderr")
    if not check(isinstance(stdout, str) and isinstance(stderr, str), "full stdout/stderr are stored"):
        return done()

    if receipt_text is not None:
        try:
            want_status, want_evidence = receipt_test_lines(run)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            check(False, f"evidence test run is well-formed: {type(exc).__name__}: {exc}")
            return done()
        have = receipt_text.splitlines()
        check(want_status in have, "receipt Test Status line matches the evidence")
        check(want_evidence in have, "receipt Test Evidence line matches the evidence")

    # Evidence integrity: everything below is recomputed, not read back.
    check(hashlib.sha256(stdout.encode("utf-8")).hexdigest() == run.get("stdout_sha256"), "stdout hash recomputes")
    check(hashlib.sha256(stderr.encode("utf-8")).hexdigest() == run.get("stderr_sha256"), "stderr hash recomputes")
    counts = parse_test_counts(stdout, stderr)
    check(counts == run.get("counts"), f"test counts re-derived from output: {counts}")
    exit_code = run.get("exit_code")
    status, reason = classify_test_run(
        exit_code if isinstance(exit_code, int) else None,
        counts,
        timed_out=bool(run.get("timed_out")),
        launch_error=run.get("launch_error"),
    )
    check(status == run.get("status"), f"status re-derived from exit code and output: {status} ({reason})")
    check(status == STATUS_PASS, f"re-derived test status is {STATUS_PASS}")

    if rerun:
        command = run.get("command")
        # Never execute a command just because an evidence file names it: the verifier must
        # state the command they are willing to run, and it must equal the recorded one.
        if check(isinstance(command, list) and bool(command) and command == verifier_test_argv,
                 "verifier's own --test-cmd equals the recorded command"):
            before = dict(untracked_file_digests(repo_path, exclude=outputs))
            try:
                fresh = run_test_command(command, repo_path, timeout_s=timeout_s)
            except ValueError as exc:
                check(False, f"re-run refused: {exc}")
            else:
                check(fresh["status"] == status and fresh["counts"] == counts,
                      f"re-run on this machine: {fresh['status']} {fresh['counts']} matches the record")
                try:
                    unchanged, msg, _ = tree_after_run(
                        repo_path, base_ref, str(patch.get("sha256")), before, already_unbound=outputs
                    )
                except RuntimeError as exc:
                    unchanged, msg = False, str(exc)
                check(unchanged, f"re-run left the worktree unchanged ({msg})")
    return done()


# ── Ed25519 evidence signatures ───────────────────────────────────────────────


def load_signing_key(key_path: Path):
    """Loads an unencrypted Ed25519 PEM private key. Refuses keys readable by group/others.
    Never prints or returns key material other than the key object."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    if not key_path.is_file():
        raise ValueError(f"signing key not found: {key_path}")
    mode = key_path.stat().st_mode & 0o077
    if mode:
        raise ValueError(f"signing key {key_path} is readable by group/others (chmod 600 it)")
    try:
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"signing key could not be loaded: {type(exc).__name__}") from None
    if not isinstance(key, ed25519.Ed25519PrivateKey):
        raise ValueError("signing key is not an Ed25519 private key")
    return key


def _raw_public_key(public_key) -> bytes:
    from cryptography.hazmat.primitives import serialization

    return public_key.public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )


def key_id_for(raw_public_key: bytes) -> str:
    return hashlib.sha256(raw_public_key).hexdigest()[:16]


def sign_evidence(evidence_bytes: bytes, private_key) -> bytes:
    """Detached signature record over SIGNATURE_CONTEXT + the exact evidence file bytes."""
    raw_pub = _raw_public_key(private_key.public_key())
    record = {
        "schema": SIGNATURE_SCHEMA,
        "algorithm": "Ed25519",
        "evidence_sha256": hashlib.sha256(evidence_bytes).hexdigest(),
        "key_id": key_id_for(raw_pub),
        "public_key": raw_pub.hex(),  # informational only; verifiers must pin their own copy
        "signature": private_key.sign(SIGNATURE_CONTEXT + evidence_bytes).hex(),
    }
    return (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8")


def load_trusted_public_key(spec: str) -> bytes:
    """Pinned verifier key: 64 hex chars (raw Ed25519) or a path to a PEM public key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    s = spec.strip().lower()
    if re.fullmatch(r"[0-9a-f]{64}", s):
        return bytes.fromhex(s)
    path = Path(spec)
    if not path.is_file():
        raise ValueError(f"trusted public key is neither 64 hex chars nor a file: {spec!r}")
    try:
        key = serialization.load_pem_public_key(path.read_bytes())
    except ValueError as exc:
        raise ValueError(f"trusted public key could not be loaded: {exc}") from None
    if not isinstance(key, ed25519.Ed25519PublicKey):
        raise ValueError("trusted public key is not Ed25519")
    return _raw_public_key(key)


def verify_evidence_signature(evidence_bytes: bytes, signature_bytes: bytes, trusted_raw_pub: bytes) -> tuple[bool, str]:
    """Checks the detached signature against the verifier's PINNED key only."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric import ed25519

    try:
        sig = json.loads(signature_bytes.decode("utf-8"))
        signature = bytes.fromhex(str(sig["signature"]))
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return False, "signature file is malformed"
    if sig.get("schema") != SIGNATURE_SCHEMA or sig.get("algorithm") != "Ed25519":
        return False, "signature file has an unknown schema or algorithm"
    pinned_id = key_id_for(trusted_raw_pub)
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(trusted_raw_pub).verify(
            signature, SIGNATURE_CONTEXT + evidence_bytes
        )
    except InvalidSignature:
        return False, f"Ed25519 signature does NOT verify under pinned key {pinned_id}"
    except ValueError:
        return False, "pinned public key is not a valid Ed25519 key"
    return True, f"Ed25519 signature verifies under pinned key {pinned_id}"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate or verify a QuantumFlex SHA-256 PR Verification Receipt (`qf-verify`)."
    )
    parser.add_argument(
        "--template",
        action="store_true",
        help="Print the standard static Verification Receipt template verbatim and exit.",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path("."),
        help="Path to isolated target git worktree (e.g. /tmp/qf-bounty-<repo>).",
    )
    parser.add_argument(
        "--base",
        default="HEAD",
        help="Git base ref for diff hashing (default: HEAD).",
    )
    parser.add_argument(
        "--expected-commit",
        default=None,
        help="Exact 40-char upstream commit SHA that `--base` MUST resolve to (fail-closed on mismatch).",
    )
    parser.add_argument(
        "--verify-receipt",
        type=Path,
        default=None,
        help="Path to an existing Verification Receipt file to verify against `--repo` at `--base`.",
    )
    parser.add_argument(
        "--test-file",
        action="append",
        type=Path,
        default=[],
        help="Test file path to verify with ASTGuard (repeatable).",
    )
    parser.add_argument(
        "--target",
        default="TargetComponent",
        help="Target component/class name for ASTGuard redeclaration checks.",
    )
    parser.add_argument(
        "--test-cmd",
        default=None,
        help=(
            "Test command to EXECUTE in --repo (no shell; split with shlex), e.g. "
            "\"python3 -m pytest -q\". Test Status is derived only from this run."
        ),
    )
    parser.add_argument(
        "--test-timeout",
        type=float,
        default=DEFAULT_TEST_TIMEOUT_S,
        help=f"Seconds before the test command is killed and the run marked INCOMPLETE (default {DEFAULT_TEST_TIMEOUT_S:.0f}).",
    )
    parser.add_argument(
        "--evidence-out",
        type=Path,
        default=None,
        help="Write the full JSON evidence record (patch digests + test run) to this path.",
    )
    parser.add_argument(
        "--verify-evidence",
        type=Path,
        default=None,
        help=(
            "Re-check an evidence JSON against --repo: recompute output hashes, counts and status, "
            "and the source revision. Combine with --verify-receipt to check the receipt names it."
        ),
    )
    parser.add_argument(
        "--rerun",
        action="store_true",
        help=(
            "With --verify-evidence: re-execute the test command here and compare results. Requires "
            "--test-cmd, which must equal the recorded command (an evidence file never picks what runs)."
        ),
    )
    parser.add_argument(
        "--sign-key",
        type=Path,
        default=None,
        help=(
            "Ed25519 PEM private key (chmod 600, unencrypted) used to sign the evidence file; "
            "writes <evidence-out>.sig. Requires --evidence-out. No default: choose the key explicitly."
        ),
    )
    parser.add_argument(
        "--trusted-pubkey",
        default=None,
        help=(
            "With --verify-evidence: pinned Ed25519 public key (64 hex chars or PEM path), obtained "
            "out of band. Makes a valid signature mandatory. The key inside a .sig file is never trusted."
        ),
    )
    parser.add_argument(
        "--signature",
        type=Path,
        default=None,
        help="With --verify-evidence: signature file (default: <evidence>.sig if it exists).",
    )
    parser.add_argument(
        "--pytest-summary",
        default=None,
        help=argparse.SUPPRESS,  # removed: self-reported summaries are rejected
    )
    parser.add_argument(
        "--human-reviewed",
        action="store_true",
        help="Confirm operator has manually inspected `git diff` prior to PR submission.",
    )
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help="Allow generating a receipt even when `git diff` is empty.",
    )
    return parser


def _stdout_file_in_repo(repo_path: Path) -> str | None:
    """If stdout is redirected into a file inside the repo (`> receipt.md`), return its path.
    Such a file exists (empty) before hashing, so the receipt would bind its own empty file."""
    try:
        out_stat = os.fstat(sys.stdout.fileno())
    except (AttributeError, OSError, ValueError):
        return None
    if not stat.S_ISREG(out_stat.st_mode):
        return None
    rc, tracked, _ = _run_git_readonly(repo_path, ["ls-files", "-z"])
    candidates = (tracked.split("\0") if rc == 0 else []) + _list_untracked(repo_path)
    for rel in candidates:
        if not rel:
            continue
        try:
            if os.path.samestat(out_stat, os.stat(repo_path / rel)):
                return rel
        except OSError:
            continue
    return None


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)

    # Flags that only mean something while generating a receipt must not be silently ignored.
    if args.template or args.verify_evidence is not None or args.verify_receipt is not None:
        generation_only = [
            flag
            for flag, value in (
                ("--sign-key", args.sign_key), ("--evidence-out", args.evidence_out),
                ("--test-file", args.test_file), ("--human-reviewed", args.human_reviewed),
                ("--expected-commit", args.expected_commit), ("--allow-empty", args.allow_empty),
                ("--test-cmd", args.test_cmd if args.template else None),
            )
            if value
        ]
        if generation_only:
            print(
                f"[FAIL-CLOSED] {', '.join(generation_only)} can be used only when generating a receipt "
                "(not with --template, --verify-receipt or --verify-evidence)",
                file=sys.stderr,
            )
            return 2

    if args.template:
        print(STATIC_RECEIPT_TEMPLATE)
        return 0

    if args.pytest_summary is not None:
        print(
            "[FAIL-CLOSED] --pytest-summary is no longer accepted: a self-reported summary is not "
            "evidence. Use --test-cmd so qf-verify runs the tests itself.",
            file=sys.stderr,
        )
        return 2

    if args.verify_evidence is None:
        misplaced = [
            flag
            for flag, value in (("--rerun", args.rerun), ("--trusted-pubkey", args.trusted_pubkey),
                                ("--signature", args.signature))
            if value
        ]
        if args.verify_receipt is not None and args.test_cmd is not None:
            misplaced.append("--test-cmd (with --verify-receipt)")
        if misplaced:
            print(
                f"[FAIL-CLOSED] {', '.join(misplaced)} can be used only with --verify-evidence "
                "(it would otherwise be silently ignored)",
                file=sys.stderr,
            )
            return 2

    repo_path = args.repo.resolve()
    if not repo_path.exists():
        print(f"[!] Target repo path does not exist: {repo_path}", file=sys.stderr)
        return 2

    if args.verify_evidence is not None:
        evidence_path = args.verify_evidence.resolve()
        if not evidence_path.is_file():
            print(f"[!] Evidence file not found: {evidence_path}", file=sys.stderr)
            return 2
        receipt_text = None
        if args.verify_receipt is not None:
            if not args.verify_receipt.is_file():
                print(f"[!] Receipt file not found: {args.verify_receipt}", file=sys.stderr)
                return 2
            receipt_text = args.verify_receipt.read_text(encoding="utf-8")
        sig_path = args.signature or evidence_path.with_name(evidence_path.name + ".sig")
        signature_bytes = sig_path.read_bytes() if sig_path.is_file() else None
        trusted_raw_pub = None
        if args.trusted_pubkey is not None:
            try:
                trusted_raw_pub = load_trusted_public_key(args.trusted_pubkey)
            except ValueError as exc:
                print(f"[FAIL-CLOSED] {exc}", file=sys.stderr)
                return 2
        try:
            ok, lines = verify_evidence(
                evidence_path.read_bytes(),
                repo_path,
                rerun=args.rerun,
                timeout_s=args.test_timeout,
                receipt_text=receipt_text,
                verifier_test_argv=shlex.split(args.test_cmd) if args.test_cmd else None,
                signature_bytes=signature_bytes,
                trusted_raw_pub=trusted_raw_pub,
                base_ref=args.base,
            )
        except ValueError as exc:
            print(f"[FAIL-CLOSED] {exc}", file=sys.stderr)
            return 2
        print("\n".join(lines))
        if not ok:
            print("[FAIL-CLOSED] evidence did not verify", file=sys.stderr)
            return 1
        print("EVIDENCE VERIFIED" + (" (re-run matched)" if args.rerun else " (not re-run)"))
        return 0

    if args.verify_receipt is not None:
        receipt_path = args.verify_receipt.resolve()
        if not receipt_path.is_file():
            print(f"[!] Receipt file not found: {receipt_path}", file=sys.stderr)
            return 2
        try:
            ok, msg = verify_receipt_binding(
                receipt_path.read_text(encoding="utf-8"),
                repo_path=repo_path,
                base_ref=args.base,
            )
        except RuntimeError as exc:
            print(f"[!] {exc}", file=sys.stderr)
            return 2
        if not ok:
            print(f"[FAIL-CLOSED] {msg}", file=sys.stderr)
            return 1
        print(msg)
        return 0

    if args.evidence_out is not None:
        out_abs = args.evidence_out.resolve()
        if out_abs == repo_path or repo_path in out_abs.parents:
            print(
                f"[FAIL-CLOSED] --evidence-out {out_abs} is inside the target repo; it would change the "
                "bound untracked files. Write evidence outside the repo.",
                file=sys.stderr,
            )
            return 2

    redirected = _stdout_file_in_repo(repo_path)
    if redirected is not None:
        print(
            f"[FAIL-CLOSED] stdout is a file inside the target repo ({redirected}); the receipt would "
            "bind its own empty file and never verify. Redirect the receipt outside the repo.",
            file=sys.stderr,
        )
        return 2

    signing_key = None
    if args.sign_key is not None:
        if args.evidence_out is None:
            print("[FAIL-CLOSED] --sign-key requires --evidence-out", file=sys.stderr)
            return 2
        try:
            signing_key = load_signing_key(args.sign_key)
        except ValueError as exc:
            print(f"[FAIL-CLOSED] {exc}", file=sys.stderr)
            return 2

    try:
        patch_meta = compute_patch_sha256(repo_path, base_ref=args.base)
    except RuntimeError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 2

    if args.expected_commit is not None:
        expected_norm = args.expected_commit.strip().lower()
        actual_commit = str(patch_meta["upstream_commit"]).lower()
        if not FULL_COMMIT_SHA_RE.match(expected_norm) or expected_norm != actual_commit:
            print(
                f"[FAIL-CLOSED] UPSTREAM_COMMIT_MISMATCH: Expected exact 40-char upstream commit "
                f"{expected_norm!r}, but repository {args.base} resolved to {actual_commit}.",
                file=sys.stderr,
            )
            return 1

    if int(patch_meta["diff_bytes"]) == 0 and not patch_meta["untracked_files"] and not args.allow_empty:
        print(
            "[!] `git diff` is empty against base ref. Stage/edit patch in your isolated worktree "
            "or pass `--template` for the static receipt.",
            file=sys.stderr,
        )
        return 1

    ast_results: list[dict[str, str | int | bool]] | None = None
    if args.test_file:
        resolved_files: list[Path] = []
        for tf in args.test_file:
            candidate = tf if tf.is_absolute() else (repo_path / tf)
            if not candidate.is_file():
                print(f"[!] Test file not found: {candidate}", file=sys.stderr)
                return 2
            resolved_files.append(candidate)

        ast_results = verify_test_files_with_ast_guard(resolved_files, target_component=args.target)
        failures = [r for r in ast_results if not r["valid"]]
        if failures:
            for fail in failures:
                print(
                    f"[FAIL-CLOSED] ASTGuard rejected {fail['file']}: "
                    f"{fail['violation']} — {fail['reason']}",
                    file=sys.stderr,
                )
            return 1

    test_run: dict[str, object] | None = None
    run_outputs: list[dict[str, str]] = []
    if args.test_cmd is not None:
        before = dict(untracked_file_digests(repo_path))
        try:
            test_argv = shlex.split(args.test_cmd)
            test_run = run_test_command(test_argv, repo_path, timeout_s=args.test_timeout)
        except ValueError as exc:
            print(f"[FAIL-CLOSED] invalid --test-cmd: {exc}", file=sys.stderr)
            return 2
        try:
            unchanged, msg, run_outputs = tree_after_run(repo_path, args.base, str(patch_meta["sha256"]), before)
            if unchanged:
                validate_run_outputs([o["path"] for o in run_outputs])
        except RuntimeError as exc:
            print(f"[!] {exc}", file=sys.stderr)
            return 2
        except ValueError as exc:
            unchanged, msg = False, str(exc)
        if not unchanged:
            print(f"[FAIL-CLOSED] {msg}. No receipt issued.", file=sys.stderr)
            return 1

    evidence_bytes: bytes | None = None
    evidence_sha256: str | None = None
    if args.evidence_out is not None:
        record = {
            "schema": EVIDENCE_SCHEMA,
            "base_ref": args.base,
            "patch": patch_meta,
            "test_run": test_run,
            "run_outputs": run_outputs,
            "ast_guard": ast_results,
            "human_reviewed": bool(args.human_reviewed),
        }
        evidence_bytes = (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8")
        evidence_sha256 = hashlib.sha256(evidence_bytes).hexdigest()

    signature_bytes = sign_evidence(evidence_bytes, signing_key) if signing_key and evidence_bytes else None
    signer_key_id = json.loads(signature_bytes)["key_id"] if signature_bytes else None

    # Evidence first: a receipt is printed only once the evidence it names exists on disk.
    if args.evidence_out is not None and evidence_bytes is not None:
        try:
            args.evidence_out.write_bytes(evidence_bytes)
            if signature_bytes is not None:
                args.evidence_out.with_name(args.evidence_out.name + ".sig").write_bytes(signature_bytes)
        except OSError as exc:
            print(f"[FAIL-CLOSED] could not write evidence: {exc}. No receipt issued.", file=sys.stderr)
            return 2

    print(
        render_receipt(
            patch_meta=patch_meta,
            test_run=test_run,
            ast_guard_results=ast_results,
            human_reviewed=args.human_reviewed,
            evidence_sha256=evidence_sha256,
            signer_key_id=signer_key_id,
            run_outputs=[o["path"] for o in run_outputs],
        )
    )

    if test_run is not None and test_run["status"] != STATUS_PASS:
        print(f"[FAIL-CLOSED] test run status {test_run['status']}: {test_run['reason']}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
