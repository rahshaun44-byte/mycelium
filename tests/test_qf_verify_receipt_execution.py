"""Adversarial tests: a qf-verify receipt may only say PASS when qf-verify itself ran the
tests and they passed. Covers pass, fail, crash, timeout, no tests, forged summaries and
forged runner output."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import qf_verify_receipt as qv  # noqa: E402

PY = sys.executable
PYTEST = f"{PY} -m pytest -q -p no:cacheprovider"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repo with one committed module and a tracked (uncommitted) change."""
    r = tmp_path / "target"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@example.com")
    _git(r, "config", "user.name", "T")
    (r / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    _git(r, "add", "calc.py")
    _git(r, "commit", "-q", "-m", "init")
    (r / "calc.py").write_text("def add(a, b):\n    return b + a\n", encoding="utf-8")
    return r


def _write(repo: Path, name: str, body: str) -> None:
    (repo / name).write_text(body, encoding="utf-8")


def _run(repo: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, str, str]:
    rc = qv.main(["--repo", str(repo), *extra])
    out = capsys.readouterr()
    return rc, out.out, out.err


# ── 1. All tests pass → PASS ──────────────────────────────────────────────────
def test_all_pass_is_pass(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", "from calc import add\n\ndef test_a():\n    assert add(1, 2) == 3\n\ndef test_b():\n    assert add(0, 0) == 0\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_ok.py")
    assert rc == 0
    assert "**Test Status:** `PASS`" in out
    assert "`2` passed, `0` failed" in out
    assert "test command executed and passed" in out


# ── 2. One test fails → FAIL ──────────────────────────────────────────────────
def test_one_failure_is_fail(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_mixed.py", "from calc import add\n\ndef test_ok():\n    assert add(1, 2) == 3\n\ndef test_bad():\n    assert add(1, 2) == 4\n")
    rc, out, err = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_mixed.py")
    assert rc == 1
    assert "**Test Status:** `FAIL`" in out
    assert "`1` failed" in out
    assert "`PASS`" not in out
    assert "NOT verified by a passing test run" in out
    assert "FAIL-CLOSED" in err


def test_collection_error_is_fail(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_broken.py", "import does_not_exist_qf\n\ndef test_x():\n    pass\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_broken.py")
    assert rc == 1
    assert "`PASS`" not in out
    assert "**Test Status:** `FAIL`" in out


# ── 3. Test command crashes → ERROR ───────────────────────────────────────────
def test_runner_crash_is_error(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "crash.py", "raise SystemExit(3)\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} crash.py")
    assert rc == 1
    assert "**Test Status:** `ERROR`" in out


def test_missing_executable_is_error(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, _ = _run(repo, capsys, "--test-cmd", "qf-no-such-test-runner-xyz")
    assert rc == 1
    assert "**Test Status:** `ERROR`" in out
    assert "could not be started" in out


def test_killed_by_signal_is_error(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "selfkill.py", "import os, signal\nprint('5 passed')\nos.kill(os.getpid(), signal.SIGKILL)\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} selfkill.py")
    assert rc == 1
    assert "**Test Status:** `ERROR`" in out


# ── 4. Test command times out → INCOMPLETE ────────────────────────────────────
def test_timeout_is_incomplete(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "slow.py", "import time\nprint('3 passed', flush=True)\ntime.sleep(30)\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} slow.py", "--test-timeout", "1")
    assert rc == 1
    assert "**Test Status:** `INCOMPLETE`" in out
    assert "`PASS`" not in out


# ── 5. No tests executed → NOT_VERIFIED ───────────────────────────────────────
def test_no_tests_collected_is_not_verified(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_empty.py", "# no tests here\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_empty.py")
    assert rc == 1
    assert "**Test Status:** `NOT_VERIFIED`" in out


def test_exit_zero_without_any_test_output_is_not_verified(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} -c pass")
    assert rc == 1
    assert "**Test Status:** `NOT_VERIFIED`" in out


def test_no_test_command_says_not_verified(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, _ = _run(repo, capsys)
    assert rc == 0  # hash-only receipt is allowed, but it must not claim tests passed
    assert "**Test Status:** `NOT_VERIFIED`" in out
    assert "`PASS`" not in out
    assert "tests + targeted edge-case checks passing" not in out  # the old unconditional claim
    assert "NOT verified by a passing test run" in out


def test_static_template_claims_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    assert qv.main(["--template"]) == 0
    out = capsys.readouterr().out
    assert "NOT_VERIFIED" in out
    assert "`PASS`" not in out
    assert "tests + targeted edge-case checks passing" not in out
    assert "verified via deterministic test harness" not in out
    assert "manually inspected and verified" not in out


# ── 6. Forged passing summary → rejected ──────────────────────────────────────
def test_supplied_pytest_summary_is_rejected(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, err = _run(repo, capsys, "--pytest-summary", "999 passed in 0.01s")
    assert rc == 2
    assert out == ""
    assert "no longer accepted" in err


def test_forged_summary_on_failing_exit_is_not_pass(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A runner that prints a passing summary but exits non-zero is not a pass."""
    _write(repo, "liar.py", "print('=== 50 passed in 0.10s ===')\nraise SystemExit(1)\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} liar.py")
    assert rc == 1
    assert "`PASS`" not in out
    assert "**Test Status:** `ERROR`" in out


def test_failures_in_output_override_exit_zero(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Exit 0 with failures reported in the runner's own output fails closed."""
    _write(repo, "wrapper.py", "print('=== 1 failed, 9 passed in 0.2s ===')\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} wrapper.py")
    assert rc == 1
    assert "**Test Status:** `FAIL`" in out


def test_early_log_line_cannot_inflate_final_counts() -> None:
    counts = qv.parse_test_counts("log: 500 passed earlier\n...\n=== 1 failed, 2 passed in 0.1s ===\n")
    assert counts["passed"] == 2 and counts["failed"] == 1


def test_forge_summary_is_parsed() -> None:
    counts = qv.parse_test_counts(
        "Ran 3 test suites in 1.2s (3.4s CPU time): 83 tests passed, 0 failed, 0 skipped (83 total tests)"
    )
    assert counts == {"passed": 83, "failed": 0, "errors": 0, "skipped": 0}


@pytest.mark.parametrize(
    ("exit_code", "counts", "kw", "expected"),
    [
        (0, {"passed": 3, "failed": 0, "errors": 0, "skipped": 0}, {}, qv.STATUS_PASS),
        (1, {"passed": 3, "failed": 1, "errors": 0, "skipped": 0}, {}, qv.STATUS_FAIL),
        (0, {"passed": 3, "failed": 0, "errors": 1, "skipped": 0}, {}, qv.STATUS_FAIL),
        (2, {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}, {}, qv.STATUS_ERROR),
        (-9, {"passed": 9, "failed": 0, "errors": 0, "skipped": 0}, {}, qv.STATUS_ERROR),
        (None, {"passed": 9, "failed": 0, "errors": 0, "skipped": 0}, {}, qv.STATUS_ERROR),
        (0, {"passed": 9, "failed": 0, "errors": 0, "skipped": 0}, {"timed_out": True}, qv.STATUS_INCOMPLETE),
        (0, {"passed": 9, "failed": 0, "errors": 0, "skipped": 0}, {"launch_error": "x"}, qv.STATUS_ERROR),
        (5, {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}, {}, qv.STATUS_NOT_VERIFIED),
        (0, {"passed": 0, "failed": 0, "errors": 0, "skipped": 4}, {}, qv.STATUS_NOT_VERIFIED),
    ],
)
def test_classification_table(exit_code, counts, kw, expected) -> None:
    status, _ = qv.classify_test_run(exit_code, counts, **kw)
    assert status == expected


# ── Guard rails and evidence ──────────────────────────────────────────────────
@pytest.mark.parametrize("cmd", ["git push origin main", "gh pr create --fill", "/usr/bin/git commit -am x"])
def test_git_and_gh_are_refused_as_test_commands(
    repo: Path, capsys: pytest.CaptureFixture[str], cmd: str
) -> None:
    rc, out, err = _run(repo, capsys, "--test-cmd", cmd)
    assert rc == 2
    assert out == ""
    assert "refusing" in err


def test_evidence_record_has_commit_command_hashes_and_versions(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_ok.py", "def test_a():\n    assert True\n")
    evidence = tmp_path / "evidence.json"
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_ok.py", "--evidence-out", str(evidence))
    assert rc == 0
    rec = json.loads(evidence.read_text(encoding="utf-8"))
    head = _git(repo, "rev-parse", "HEAD")
    assert rec["patch"]["upstream_commit"] == head
    run = rec["test_run"]
    assert run["status"] == "PASS"
    assert run["command"][-1] == "test_ok.py"
    assert run["exit_code"] == 0
    assert len(run["stdout_sha256"]) == 64 and run["stdout_sha256"] in out
    assert run["started_utc"].endswith("Z")
    assert set(run["tool_versions"]) >= {"python", "platform", "git"}
    # The receipt still binds to the diff and verifies against the repo afterwards
    receipt = tmp_path / "receipt.md"
    receipt.write_text(out, encoding="utf-8")
    assert qv.main(["--repo", str(repo), "--verify-receipt", str(receipt)]) == 0
