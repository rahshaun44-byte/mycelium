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
import subprocess
import sys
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

STATIC_RECEIPT_TEMPLATE = f"""### Verification Receipt (`qf-verify`)
- **Operator:** `{OPERATOR_HANDLE}` ({OPERATOR_LABEL})
- **Scope:** Local isolated worktree execution (`pytest` + `ASTGuard` static integrity check)
- **Test Status:** `NOT_VERIFIED` — template only; generate a real receipt with `--test-cmd`
- **Human Review:** PENDING
- **AI Assistance Disclosure:** Local/gated synthesis used for draft patch; NOT verified by a passing test run"""


def _run_git_readonly(repo_path: Path, args: list[str]) -> tuple[int, str, str]:
    """Executes strictly read-only git inspection commands."""
    allowed_subcommands = {"rev-parse", "diff", "status"}
    if not args or args[0] not in allowed_subcommands:
        raise ValueError(f"Disallowed git subcommand for read-only receipt generator: {args!r}")

    proc = subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def compute_patch_sha256(repo_path: Path, base_ref: str = "HEAD") -> dict[str, str | int]:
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
    digest = hashlib.sha256(bound_payload).hexdigest()
    return {
        "base_commit": full_commit[:7],
        "upstream_commit": full_commit,
        "diff_bytes": len(normalized),
        "changed_files": changed_files,
        "diff_sha256": diff_digest,
        "sha256": digest,
        "handle": f"qf-verify:{digest[:16]}",
    }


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

    live_meta = compute_patch_sha256(repo_path, base_ref=base_ref)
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
OUTPUT_TAIL_CHARS = 2000

# "12 passed", "1 failed", "3 errors", "2 skipped" (pytest); "4 passed; 0 failed; 1 skipped" (forge)
_COUNT_RE = re.compile(
    r"\b(\d+)\s+(?:tests?\s+)?(passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b",
    re.IGNORECASE,
)
# Commands that could publish or mutate history are never run as a "test command".
_REFUSED_TEST_EXECUTABLES = {"git", "gh"}


def parse_test_counts(output: str) -> dict[str, int]:
    """Counts parsed from the test runner's own output. Takes the last value seen per kind
    (pytest prints its final summary last), so earlier log lines can't inflate it."""
    last: dict[str, int] = {}
    for number, kind in _COUNT_RE.findall(output):
        kind = kind.lower()
        last["errors" if kind in ("error", "errors") else kind] = int(number)
    return {
        "passed": last.get("passed", 0),
        # xpassed = a test expected to fail passed unexpectedly; count it against the run
        "failed": last.get("failed", 0) + last.get("xpassed", 0),
        "errors": last.get("errors", 0),
        "skipped": last.get("skipped", 0) + last.get("xfailed", 0) + last.get("deselected", 0),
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


def run_test_command(
    test_argv: list[str],
    repo_path: Path,
    timeout_s: float = DEFAULT_TEST_TIMEOUT_S,
) -> dict[str, object]:
    """Runs the test command (no shell) in `repo_path` and records what really happened.
    The command executes the target repository's code — run it only in an isolated worktree."""
    if not test_argv:
        raise ValueError("empty test command")
    if Path(test_argv[0]).name in _REFUSED_TEST_EXECUTABLES:
        raise ValueError(f"refusing to run {test_argv[0]!r} as a test command")

    started = datetime.now(timezone.utc)
    t0 = time.monotonic()
    exit_code: int | None = None
    stdout = stderr = ""
    timed_out = False
    launch_error: str | None = None
    try:
        proc = subprocess.Popen(
            test_argv,
            cwd=str(repo_path),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,  # so a timeout kills the whole process group
        )
    except OSError as exc:
        launch_error = f"{type(exc).__name__}: {exc}"
    else:
        try:
            stdout, stderr = proc.communicate(timeout=timeout_s)
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = proc.communicate()
            exit_code = proc.returncode
    duration = time.monotonic() - t0

    counts = parse_test_counts(stdout + "\n" + stderr)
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
        "stdout_tail": stdout[-OUTPUT_TAIL_CHARS:],
        "stderr_tail": stderr[-OUTPUT_TAIL_CHARS:],
        "tool_versions": _tool_versions(),
    }


def render_receipt(
    patch_meta: dict[str, str | int],
    test_run: dict[str, object] | None = None,
    ast_guard_results: list[dict[str, str | int | bool]] | None = None,
    human_reviewed: bool = False,
) -> str:
    """Formats the standardized Verification Receipt (`qf-verify`) Markdown block.
    Test Status comes only from `test_run` (a command this script executed itself)."""
    timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if test_run is None:
        test_status = f"`{STATUS_NOT_VERIFIED}` — no test command was executed for this receipt"
        test_evidence = None
    else:
        counts = test_run["counts"]
        assert isinstance(counts, dict)
        test_status = (
            f"`{test_run['status']}` — {test_run['reason']} "
            f"(`{counts['passed']}` passed, `{counts['failed']}` failed, "
            f"`{counts['errors']}` error(s), `{counts['skipped']}` skipped)"
        )
        cmd = " ".join(shlex.quote(str(a)) for a in test_run["command"])  # type: ignore[union-attr]
        versions = test_run["tool_versions"]
        assert isinstance(versions, dict)
        test_evidence = (
            f"command `{cmd}` | exit `{test_run['exit_code']}` | `{test_run['duration_s']}s` | "
            f"started `{test_run['started_utc']}` | stdout `sha256:{test_run['stdout_sha256']}` | "
            f"stderr `sha256:{test_run['stderr_sha256']}` | python `{versions['python']}` | "
            f"`{versions['platform']}` | `{versions['git']}`"
        )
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
        f"- **Test Status:** {test_status}",
    ]
    if test_evidence is not None:
        lines.append(f"- **Test Evidence:** {test_evidence}")
    lines.append(f"- **Human Review:** {review_line}")
    lines.append(
        "- **AI Assistance Disclosure:** Local/gated synthesis used for draft patch; "
        + (
            "test command executed and passed (see Test Evidence)"
            if verified
            else "NOT verified by a passing test run"
        )
    )
    return "\n".join(lines)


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


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)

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

    repo_path = args.repo.resolve()
    if not repo_path.exists():
        print(f"[!] Target repo path does not exist: {repo_path}", file=sys.stderr)
        return 2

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

    if int(patch_meta["diff_bytes"]) == 0 and not args.allow_empty:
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
    if args.test_cmd is not None:
        try:
            test_argv = shlex.split(args.test_cmd)
            test_run = run_test_command(test_argv, repo_path, timeout_s=args.test_timeout)
        except ValueError as exc:
            print(f"[FAIL-CLOSED] invalid --test-cmd: {exc}", file=sys.stderr)
            return 2

    print(
        render_receipt(
            patch_meta=patch_meta,
            test_run=test_run,
            ast_guard_results=ast_results,
            human_reviewed=args.human_reviewed,
        )
    )

    if args.evidence_out is not None:
        record = {
            "schema": "qf-verify-evidence/1",
            "patch": patch_meta,
            "test_run": test_run,
            "ast_guard": ast_results,
            "human_reviewed": bool(args.human_reviewed),
        }
        args.evidence_out.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    if test_run is not None and test_run["status"] != STATUS_PASS:
        print(f"[FAIL-CLOSED] test run status {test_run['status']}: {test_run['reason']}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
