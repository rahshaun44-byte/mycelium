"""Adversarial tests for qf-verify's snapshot-first design.

A receipt may only say PASS when qf-verify itself exported the exact source snapshot into a
clean environment, ran the tests there, and they passed. Covers: statuses, forged summaries,
snapshot integrity (tracked/untracked changes, malicious .gitignore, crafted bytecode, pytest
config), environment-based test selection, credential/network isolation, background processes
(Linux and the macOS fallback path), evidence re-verification and Ed25519 signatures.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import py_compile
import subprocess
import sys
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import qf_verify_receipt as qv  # noqa: E402

PY = sys.executable
PYTEST = f"{PY} -m pytest -q -p no:cacheprovider"
SCRIPT = REPO_ROOT / "scripts" / "qf_verify_receipt.py"
HAVE_BWRAP = qv.bwrap_version() is not None
ISOLATIONS = [pytest.param("bwrap", marks=pytest.mark.skipif(not HAVE_BWRAP, reason="bubblewrap unavailable")), "none"]

OK_TEST = "from calc import add\n\ndef test_a():\n    assert add(1, 2) == 3\n"
OK_CMD = f"{PYTEST} test_ok.py"
MIXED_TEST = "from calc import add\n\ndef test_ok():\n    assert add(1, 2) == 3\n\ndef test_bad():\n    assert add(1, 2) == 4\n"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repo with one committed module and a tracked, uncommitted change."""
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
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def _run(repo: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, str, str]:
    rc = qv.main(["--repo", str(repo), *extra])
    out = capsys.readouterr()
    return rc, out.out, out.err


def _mint(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], cmd: str = OK_CMD,
          *extra: str) -> tuple[int, Path, Path]:
    evidence = tmp_path / "out" / "evidence.json"
    evidence.parent.mkdir(exist_ok=True)
    rc, out, _ = _run(repo, capsys, "--test-cmd", cmd, "--evidence-out", str(evidence), *extra)
    receipt = tmp_path / "out" / "receipt.md"
    receipt.write_text(out, encoding="utf-8")
    return rc, evidence, receipt


def _verify(capsys: pytest.CaptureFixture[str], evidence: Path, *extra: str) -> tuple[int, str]:
    rc = qv.main(["--verify-evidence", str(evidence), *extra])
    out = capsys.readouterr()
    return rc, out.out + out.err


def _plain_pytest(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST")}
    return subprocess.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], cwd=repo,
                          capture_output=True, text=True, env=env)


def _tree_state(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink()}


# ── Statuses: PASS only for a real, passing run ───────────────────────────────


@pytest.mark.parametrize("iso", ISOLATIONS)
def test_all_pass_is_pass(repo: Path, capsys: pytest.CaptureFixture[str], iso: str) -> None:
    _write(repo, "test_ok.py", OK_TEST + "\ndef test_b():\n    assert add(0, 0) == 0\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", OK_CMD, "--isolation", iso)
    assert rc == 0, out
    assert "**Test Status:** `PASS`" in out and "`2` passed, `0` failed" in out


@pytest.mark.parametrize("iso", ISOLATIONS)
def test_one_failure_is_fail(repo: Path, capsys: pytest.CaptureFixture[str], iso: str) -> None:
    _write(repo, "test_mixed.py", MIXED_TEST)
    rc, out, err = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_mixed.py", "--isolation", iso)
    assert rc == 1 and "**Test Status:** `FAIL`" in out and "`1` failed" in out and "FAIL-CLOSED" in err


def test_collection_error_is_fail(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_broken.py", "import does_not_exist_qf\n\ndef test_x():\n    pass\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_broken.py")
    assert rc == 1 and "**Test Status:** `FAIL`" in out


def test_runner_crash_is_error(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "crash.py", "raise SystemExit(3)\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} crash.py")
    assert rc == 1 and "**Test Status:** `ERROR`" in out


def test_missing_executable_is_error(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, _ = _run(repo, capsys, "--test-cmd", "qf-no-such-test-runner-xyz")
    assert rc == 1 and "**Test Status:** `ERROR`" in out and "could not be started" in out


@pytest.mark.parametrize("iso", ISOLATIONS)
def test_killed_by_signal_is_error(repo: Path, capsys: pytest.CaptureFixture[str], iso: str) -> None:
    _write(repo, "selfkill.py", "import os, signal\nprint('5 passed', flush=True)\nos.kill(os.getpid(), signal.SIGKILL)\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} selfkill.py", "--isolation", iso)
    assert rc == 1 and "`PASS`" not in out.split("**Test Status:**")[1].splitlines()[0]


@pytest.mark.parametrize("iso", ISOLATIONS)
def test_timeout_is_incomplete(repo: Path, capsys: pytest.CaptureFixture[str], iso: str) -> None:
    _write(repo, "slow.py", "import time\nprint('3 passed', flush=True)\ntime.sleep(60)\n")
    t0 = time.monotonic()
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} slow.py", "--test-timeout", "1", "--isolation", iso)
    assert time.monotonic() - t0 < 20
    assert rc == 1 and "**Test Status:** `INCOMPLETE`" in out


def test_no_tests_collected_is_not_verified(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_empty.py", "# no tests here\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_empty.py")
    assert rc == 1 and "**Test Status:** `NOT_VERIFIED`" in out


def test_exit_zero_without_test_output_is_not_verified(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} -c pass")
    assert rc == 1 and "**Test Status:** `NOT_VERIFIED`" in out


def test_no_test_command_says_not_verified(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, _ = _run(repo, capsys)
    assert rc == 0  # a snapshot-only receipt is allowed, but claims no tests
    assert "**Test Status:** `NOT_VERIFIED`" in out and "NOT verified by a passing test run" in out


def test_static_template_claims_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    assert qv.main(["--template"]) == 0
    out = capsys.readouterr().out
    assert "NOT_VERIFIED" in out and "`PASS`" not in out and "manually inspected and verified" not in out
    scope = [ln for ln in out.splitlines() if "**Scope:**" in ln][0]
    assert "pytest" not in scope and "executed" not in scope


def test_supplied_pytest_summary_is_rejected(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, err = _run(repo, capsys, "--pytest-summary", "999 passed in 0.01s")
    assert rc == 2 and out == "" and "no longer accepted" in err


def test_passing_summary_with_failing_exit_is_not_pass(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "liar.py", "print('=== 50 passed in 0.10s ===')\nraise SystemExit(1)\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} liar.py")
    assert rc == 1 and "**Test Status:** `ERROR`" in out


def test_failures_in_summary_override_exit_zero(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "wrapper.py", "print('=== 1 failed, 9 passed in 0.2s ===')\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} wrapper.py")
    assert rc == 1 and "**Test Status:** `FAIL`" in out


def test_non_strict_xpass_is_pass(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_x.py", "import pytest\n\ndef test_ok():\n    assert True\n\n"
                              "@pytest.mark.xfail(strict=False)\ndef test_xp():\n    assert True\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_x.py")
    assert rc == 0, out


def test_counts_only_from_final_summary_line() -> None:
    assert qv.parse_test_counts("captured: 2 failed\n=== 10 passed in 1s ===\n")["failed"] == 0
    assert qv.parse_test_counts("=== 10 passed in 1s ===\n", "plugin: 0 passed\n")["passed"] == 10
    assert qv.parse_test_counts("\x1b[32m=== 3 passed in 0.1s ===\x1b[0m\n")["passed"] == 3
    counts = qv.parse_test_counts("log: 500 passed earlier\n=== 1 failed, 2 passed in 0.1s ===\n")
    assert counts["passed"] == 2 and counts["failed"] == 1
    assert qv.parse_test_counts(
        "Ran 3 test suites in 1.2s (3.4s CPU time): 83 tests passed, 0 failed, 0 skipped (83 total tests)"
    ) == {"passed": 83, "failed": 0, "errors": 0, "skipped": 0}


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
    assert qv.classify_test_run(exit_code, counts, **kw)[0] == expected


# ── Snapshot integrity ────────────────────────────────────────────────────────


def test_users_repo_index_objects_and_worktree_are_never_written(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    # The test run itself tries to modify sources and drop files — in the export, not the repo.
    _write(repo, "vandal.py", "open('calc.py', 'w').write('x = 1\\n')\nopen('dropped.txt', 'w').write('x')\n"
                              "print('=== 1 passed in 0.1s ===')\n")
    git_before, tree_before = _tree_state(repo / ".git"), _tree_state(repo)
    rc, _, _ = _mint(repo, tmp_path, capsys, f"{PY} vandal.py")
    assert rc == 0
    assert _tree_state(repo / ".git") == git_before  # index, objects, refs, config: byte-identical
    assert _tree_state(repo) == tree_before
    assert not (repo / "dropped.txt").exists()


def test_untracked_files_are_part_of_the_snapshot(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "helper.py", "VALUE = 3\n")
    _write(repo, "test_ok.py", "from helper import VALUE\n\ndef test_v():\n    assert VALUE == 3\n")
    rc, _, receipt = _mint(repo, tmp_path, capsys)
    assert rc == 0
    assert qv.main(["--repo", str(repo), "--verify-receipt", str(receipt)]) == 0
    capsys.readouterr()


@pytest.mark.parametrize("change", ["modify_tracked", "modify_untracked", "add_untracked", "delete_untracked"])
def test_any_source_change_after_minting_breaks_the_receipt(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    _write(repo, "helper.py", "VALUE = 3\n")
    _write(repo, "test_ok.py", OK_TEST)
    _, _, receipt = _mint(repo, tmp_path, capsys)
    if change == "modify_tracked":
        _write(repo, "calc.py", "def add(a, b):\n    return a + b + 0\n")
    elif change == "modify_untracked":
        _write(repo, "helper.py", "VALUE = 4\n")
    elif change == "add_untracked":
        _write(repo, "conftest.py", "import pytest\n")
    else:
        (repo / "helper.py").unlink()
    rc = qv.main(["--repo", str(repo), "--verify-receipt", str(receipt)])
    assert rc == 1 and "PATCH_DIGEST_MISMATCH" in capsys.readouterr().err


def test_malicious_self_ignoring_gitignore_cannot_hide_code_from_the_run(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A conftest hidden by a self-ignoring .gitignore makes a plain run pass; it is not in the
    snapshot, so qf-verify still reports the real FAIL."""
    _write(repo, "test_mixed.py", MIXED_TEST)
    _write(repo, "test_ok.py", OK_TEST)
    _write(repo, ".gitignore", ".gitignore\nconftest.py\n")
    _write(repo, "conftest.py", "collect_ignore = ['test_mixed.py']\n")
    assert _plain_pytest(repo).returncode == 0  # the trick works on a plain run
    rc, out, _ = _run(repo, capsys, "--test-cmd", PYTEST)
    assert rc == 1 and "**Test Status:** `FAIL`" in out


def test_crafted_unchecked_bytecode_is_excluded(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An unchecked-hash .pyc is loaded by Python without looking at the source. Excluded from
    the snapshot, so the bound source is what actually runs."""
    _write(repo, "test_ok.py", OK_TEST)
    evil = tmp_path / "evil_calc.py"
    evil.write_text("def add(a, b):\n    return 999\n", encoding="utf-8")
    pyc = Path(importlib.util.cache_from_source(str(repo / "calc.py")))
    pyc.parent.mkdir(exist_ok=True)
    py_compile.compile(str(evil), cfile=str(pyc), invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    assert _plain_pytest(repo, "test_ok.py").returncode != 0  # plain run executes the crafted bytecode
    rc, out, _ = _run(repo, capsys, "--test-cmd", OK_CMD)
    assert rc == 0, out
    assert "`0` bytecode file(s) excluded" not in out  # the crafted .pyc (and pytest's own) were dropped


def test_ignored_pytest_ini_cannot_deselect_failures(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_mixed.py", MIXED_TEST)
    _write(repo, ".gitignore", "pytest.ini\n")
    _write(repo, "pytest.ini", "[pytest]\naddopts = --deselect test_mixed.py::test_bad\n")
    assert _plain_pytest(repo, "test_mixed.py").returncode == 0
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_mixed.py")
    assert rc == 1 and "**Test Status:** `FAIL`" in out


def test_pytest_ini_added_after_minting_breaks_the_receipt(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, _, receipt = _mint(repo, tmp_path, capsys)
    _write(repo, "pytest.ini", "[pytest]\naddopts = -k nothing\n")
    assert qv.main(["--repo", str(repo), "--verify-receipt", str(receipt)]) == 1
    capsys.readouterr()


def test_snapshot_ignores_machine_local_global_excludes(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """core.excludesFile is not part of the patch, so it doesn't decide what is captured."""
    ignore = tmp_path / "global_ignore"
    ignore.write_text("helper_local.py\n", encoding="utf-8")
    _git(repo, "config", "core.excludesFile", str(ignore))
    _write(repo, "helper_local.py", "X = 1\n")
    _write(repo, "test_ok.py", "from helper_local import X\n\ndef test_x():\n    assert X == 1\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", OK_CMD)
    assert rc == 0, out


# ── Controlled environment ────────────────────────────────────────────────────


@pytest.mark.parametrize("iso", ISOLATIONS)
def test_inherited_pytest_addopts_cannot_select_tests(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, iso: str
) -> None:
    _write(repo, "test_mixed.py", MIXED_TEST)
    monkeypatch.setenv("PYTEST_ADDOPTS", "--deselect test_mixed.py::test_bad")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_mixed.py", "--isolation", iso)
    assert rc == 1 and "`1` failed" in out


@pytest.mark.parametrize("iso", ISOLATIONS)
def test_inherited_pythonpath_cannot_inject_code(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, iso: str
) -> None:
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    (shadow / "calc.py").write_text("def add(a, b):\n    return 999\n", encoding="utf-8")
    (shadow / "sitecustomize.py").write_text("raise SystemExit('injected')\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(shadow))
    _write(repo, "test_ok.py", OK_TEST)
    rc, out, _ = _run(repo, capsys, "--test-cmd", OK_CMD, "--isolation", iso)
    assert rc == 0, out


@pytest.mark.parametrize("name", ["PYTEST_ADDOPTS", "PYTHONPATH", "LD_PRELOAD", "GH_TOKEN", "AWS_SECRET_ACCESS_KEY",
                                  "MY_API_KEY", "DB_PASSWORD", "GIT_DIR"])
def test_risky_pass_env_names_are_refused(repo: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:
    rc, out, err = _run(repo, capsys, "--test-cmd", OK_CMD, "--pass-env", name)
    assert rc == 2 and out == "" and "refusing to pass" in err


def test_passed_env_value_is_recorded_only_as_hash(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QF_FEATURE_FLAG", "on-value-xyz")
    _write(repo, "test_ok.py", "import os\n\ndef test_f():\n    assert os.environ['QF_FEATURE_FLAG'] == 'on-value-xyz'\n")
    rc, evidence, _ = _mint(repo, tmp_path, capsys, OK_CMD, "--pass-env", "QF_FEATURE_FLAG")
    assert rc == 0
    text = evidence.read_text(encoding="utf-8")
    assert "on-value-xyz" not in text.split('"stdout"')[0]
    env = json.loads(text)["test_run"]["environment"]
    assert env["QF_FEATURE_FLAG"] == "sha256:" + hashlib.sha256(b"on-value-xyz").hexdigest()


@pytest.mark.parametrize("iso", ISOLATIONS)
def test_home_is_a_fresh_directory(repo: Path, capsys: pytest.CaptureFixture[str], iso: str) -> None:
    _write(repo, "probe.py", f"import os\nassert os.environ['HOME'] != {str(Path.home())!r}\n"
                             "assert not os.listdir(os.environ['HOME'])\nprint('=== 1 passed in 0.1s ===')\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} probe.py", "--isolation", iso)
    assert rc == 0, out


@pytest.mark.skipif(not HAVE_BWRAP, reason="bubblewrap unavailable")
def test_sandbox_hides_credentials_repo_and_network(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    probe = (
        "import os, socket, sys\n"
        f"assert not os.path.exists({str(Path.home() / '.ssh')!r}), 'real ~/.ssh visible'\n"
        f"assert not os.path.exists({str(repo)!r}), 'target repo visible'\n"
        "s = socket.socket(); s.settimeout(3)\n"
        "try:\n    s.connect(('1.1.1.1', 53)); sys.exit('network reachable')\n"
        "except OSError:\n    pass\n"
        "print('=== 1 passed in 0.1s ===')\n"
    )
    _write(repo, "probe.py", probe)
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} probe.py", "--isolation", "bwrap")
    assert rc == 0, out
    assert "`bwrap` sandbox (no network" in out


def test_isolation_none_is_stated_honestly(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    rc, out, err = _run(repo, capsys, "--test-cmd", OK_CMD, "--isolation", "none")
    assert rc == 0
    assert "isolation `NONE` — environment-only" in out and "no OS sandbox" in err


# ── Publishing tripwire (secondary to the sandbox) ────────────────────────────


@pytest.mark.parametrize("argv", [
    ["git", "push"], ["/usr/bin/gh", "pr", "create"], ["env", "git", "push"], ["env", "-u", "HOME", "git", "push"],
    ["sudo", "-u", "root", "git", "push"], ["timeout", "-s", "KILL", "60", "git", "push"], ["env", "-S", "git push"],
    ["sh", "-c", "pytest && exec git push"], ["sh", "-c", "if true; then git push; fi"], ["bash", "-lc", "$(git push)"],
])
def test_git_and_gh_refused(argv: list[str]) -> None:
    with pytest.raises(ValueError, match="git/gh"):
        qv._refuse_publishing_commands(argv)


@pytest.mark.parametrize("argv", [["pytest", "-k", "test_git"], ["pytest", "tests/test_git.py"], [PY, "-m", "pytest", "github_api"]])
def test_ordinary_names_containing_git_allowed(argv: list[str]) -> None:
    qv._refuse_publishing_commands(argv)


def test_refused_command_never_runs(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, err = _run(repo, capsys, "--test-cmd", "env git push origin main")
    assert rc == 2 and out == "" and "refusing" in err


# ── Background processes and cleanup ──────────────────────────────────────────

_DAEMON = (
    "import subprocess, sys\n"
    "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)', '{marker}'], start_new_session={escape})\n"
    "print('=== 1 passed in 0.1s ===', flush=True)\n"
)


def _alive(marker: str) -> bool:
    return subprocess.run(["pgrep", "-f", marker], capture_output=True).returncode == 0


@pytest.mark.skipif(not HAVE_BWRAP, reason="bubblewrap unavailable")
def test_bwrap_kills_even_escaped_background_processes(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    marker = f"qfmark-{os.getpid()}-esc"
    _write(repo, "daemon.py", _DAEMON.format(marker=marker, escape=True))
    t0 = time.monotonic()
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} daemon.py", "--isolation", "bwrap", "--test-timeout", "30")
    assert time.monotonic() - t0 < 15 and rc == 0, out
    time.sleep(0.5)
    assert not _alive(marker)


def test_no_sandbox_kills_group_children_and_is_not_blocked_by_escapees(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stay, escape = f"qfmark-{os.getpid()}-grp", f"qfmark-{os.getpid()}-sid"
    _write(repo, "daemon.py", _DAEMON.format(marker=stay, escape=False)
           + _DAEMON.format(marker=escape, escape=True).split("\n", 1)[1])
    try:
        t0 = time.monotonic()
        rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} daemon.py", "--isolation", "none", "--test-timeout", "30")
        assert time.monotonic() - t0 < 15 and rc == 0, out
        time.sleep(0.5)
        assert not _alive(stay)  # same process group: killed
    finally:
        subprocess.run(["pkill", "-f", escape], capture_output=True)  # escaped setsid: documented limit


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")
def test_linux_kills_group_before_leader_is_reaped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bool] = []
    real_killpg = qv.os.killpg

    def spy(pgid: int, sig: int) -> None:
        calls.append(Path(f"/proc/{pgid}").exists())  # leader still a (zombie) process?
        real_killpg(pgid, sig)

    monkeypatch.setattr(qv.os, "killpg", spy)
    src = tmp_path / "src"
    src.mkdir()
    (src / "quick.py").write_text("print('=== 1 passed in 0.1s ===')\n", encoding="utf-8")
    run = qv.run_test_command([PY, "quick.py"], src, tmp_path, timeout_s=30, isolation="none")
    assert run["status"] == "PASS" and calls and all(calls)


def test_macos_fallback_without_waitid_still_kills_the_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """macOS has no os.waitid: the fallback must still kill leftover group members."""
    monkeypatch.delattr(qv.os, "waitid")
    killed: list[int] = []
    real_killpg = qv.os.killpg
    monkeypatch.setattr(qv.os, "killpg", lambda pg, sig: (killed.append(pg), real_killpg(pg, sig)))
    marker = f"qfmark-{os.getpid()}-mac"
    src = tmp_path / "src"
    src.mkdir()
    (src / "daemon.py").write_text(_DAEMON.format(marker=marker, escape=False), encoding="utf-8")
    run = qv.run_test_command([PY, "daemon.py"], src, tmp_path, timeout_s=30, isolation="none")
    time.sleep(0.5)
    assert run["status"] == "PASS" and killed and not _alive(marker)


# ── Evidence: reconstruct and reproduce ───────────────────────────────────────


def test_evidence_records_snapshot_command_environment_and_results(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    rc, evidence, receipt = _mint(repo, tmp_path, capsys)
    assert rc == 0
    rec = json.loads(evidence.read_text(encoding="utf-8"))
    snap, run = rec["snapshot"], rec["test_run"]
    assert snap["upstream_commit"] == _git(repo, "rev-parse", "HEAD")
    assert len(snap["tree"]) == 40 and len(snap["snapshot_sha256"]) == 64
    archive = Path(str(evidence) + ".snapshot.tar")
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == snap["archive_sha256"]
    assert run["command"][-1] == "test_ok.py" and run["exit_code"] == 0 and run["duration_s"] >= 0
    assert run["environment"]["HOME"] != str(Path.home()) and "PYTEST_ADDOPTS" not in run["environment"]
    assert run["isolation"]["mode"] in ("bwrap", "none")
    assert run["counts"]["passed"] == 1 and run["started_utc"].endswith("Z")
    assert f"snapshot-sha256:{snap['snapshot_sha256']}" in receipt.read_text(encoding="utf-8")


def test_evidence_round_trip_and_rerun_reproduce(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, receipt = _mint(repo, tmp_path, capsys)
    rc, out = _verify(capsys, evidence, "--verify-receipt", str(receipt))
    assert rc == 0, out
    assert "[OK] snapshot content digest recomputes" in out and "[OK] snapshot git tree id recomputes" in out
    rc, out = _verify(capsys, evidence, "--rerun", "--test-cmd", OK_CMD)
    assert rc == 0, out
    assert "re-run matched on this machine" in out


def test_verification_needs_no_access_to_the_original_repo(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import shutil

    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    shutil.rmtree(repo)  # a verifier elsewhere has only the evidence + snapshot archive
    rc, out = _verify(capsys, evidence, "--rerun", "--test-cmd", OK_CMD)
    assert rc == 0, out


def test_rerun_requires_the_verifier_to_name_the_same_command(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    rc, out = _verify(capsys, evidence, "--rerun")
    assert rc == 1 and "[FAIL] verifier's own --test-cmd equals the recorded command" in out
    assert _verify(capsys, evidence, "--rerun", "--test-cmd", f"{PY} -c pass")[0] == 1


def test_tampered_archive_fails(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    archive = Path(str(evidence) + ".snapshot.tar")
    data = bytearray(archive.read_bytes())
    data[data.find(b"return b + a")] = ord("R")
    archive.write_bytes(bytes(data))
    rc, out = _verify(capsys, evidence)
    assert rc == 1 and "[FAIL] snapshot archive hash matches" in out and "[FAIL] snapshot content digest" in out


def test_missing_archive_fails(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    Path(str(evidence) + ".snapshot.tar").unlink()
    rc, out = _verify(capsys, evidence)
    assert rc == 1 and "[FAIL] snapshot archive present" in out


def test_tampered_output_fails(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    rec = json.loads(evidence.read_text(encoding="utf-8"))
    rec["test_run"]["stdout"] += "\nextra\n"
    evidence.write_text(json.dumps(rec), encoding="utf-8")
    rc, out = _verify(capsys, evidence)
    assert rc == 1 and "[FAIL] stdout hash recomputes" in out


def test_failing_run_evidence_does_not_verify(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_mixed.py", MIXED_TEST)
    rc, evidence, _ = _mint(repo, tmp_path, capsys, f"{PYTEST} test_mixed.py")
    assert rc == 1
    rc, out = _verify(capsys, evidence)
    assert rc == 1 and "[FAIL] re-derived test status is PASS" in out


def _forge_pass(evidence: Path) -> None:
    """Rewrite a FAIL record into an internally consistent PASS (every hash recomputed)."""
    rec = json.loads(evidence.read_text(encoding="utf-8"))
    run = rec["test_run"]
    run["stdout"], run["stderr"] = "=== 2 passed in 0.01s ===\n", ""
    run["stdout_sha256"] = hashlib.sha256(run["stdout"].encode()).hexdigest()
    run["stderr_sha256"] = hashlib.sha256(b"").hexdigest()
    run["exit_code"] = 0
    run["counts"] = qv.parse_test_counts(run["stdout"])
    run["status"], run["reason"] = qv.classify_test_run(0, run["counts"])
    evidence.write_text(json.dumps(rec), encoding="utf-8")


def test_fully_forged_record_is_caught_by_receipt_by_rerun_and_by_signature(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_mixed.py", MIXED_TEST)
    cmd = f"{PYTEST} test_mixed.py"
    key, pub = _key(tmp_path)
    _, evidence, receipt = _mint(repo, tmp_path, capsys, cmd, "--sign-key", str(key))
    _forge_pass(evidence)
    assert _verify(capsys, evidence)[0] == 0  # unsigned, unpinned: only self-consistent (documented)
    rc, out = _verify(capsys, evidence, "--verify-receipt", str(receipt))
    assert rc == 1 and "[FAIL] receipt names this evidence file" in out
    rc, out = _verify(capsys, evidence, "--rerun", "--test-cmd", cmd)
    assert rc == 1 and "[FAIL] re-run in a fresh export" in out
    rc, out = _verify(capsys, evidence, "--trusted-pubkey", pub)
    assert rc == 1 and "does NOT verify" in out


def test_edited_receipt_lines_fail(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, receipt = _mint(repo, tmp_path, capsys)
    original = receipt.read_text(encoding="utf-8")
    for old, new, label in (
        ("`1` passed", "`250` passed", "receipt Test Status line matches"),
        ("`0` bytecode file(s) excluded", "`9` bytecode file(s) excluded", "receipt Snapshot line matches"),
        ("`UNSIGNED`", "`SIGNED` (Ed25519 key `deadbeefdeadbeef`)", "receipt evidence-integrity claim"),
    ):
        receipt.write_text(original.replace(old, new), encoding="utf-8")
        rc, out = _verify(capsys, evidence, "--verify-receipt", str(receipt))
        assert rc == 1 and f"[FAIL] {label}" in out, label


@pytest.mark.parametrize("bad_run", [
    {"stdout": "", "stderr": ""},
    {"stdout": "", "stderr": "", "counts": "nope", "command": 5, "tool_versions": [], "status": "PASS", "reason": "x"},
])
def test_malformed_evidence_fails_closed(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], bad_run: dict) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, receipt = _mint(repo, tmp_path, capsys)
    rec = json.loads(evidence.read_text(encoding="utf-8"))
    rec["test_run"] = bad_run
    evidence.write_text(json.dumps(rec), encoding="utf-8")
    rc, out = _verify(capsys, evidence, "--verify-receipt", str(receipt))
    assert rc == 1 and "[FAIL]" in out


def test_garbage_and_old_schema_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    assert _verify(capsys, bad)[0] == 1
    bad.write_text(json.dumps({"schema": "qf-verify-evidence/3"}), encoding="utf-8")
    rc, out = _verify(capsys, bad)
    assert rc == 1 and f"[FAIL] schema is {qv.EVIDENCE_SCHEMA}" in out


# ── Ed25519 signatures ────────────────────────────────────────────────────────


def _key(tmp_path: Path, name: str = "signer.pem", mode: int = 0o600) -> tuple[Path, str]:
    key = ed25519.Ed25519PrivateKey.generate()
    path = tmp_path / name
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    path.chmod(mode)
    return path, key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def test_signed_evidence_verifies_only_under_pinned_key(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    key, pub = _key(tmp_path)
    rc, evidence, receipt = _mint(repo, tmp_path, capsys, OK_CMD, "--sign-key", str(key))
    assert rc == 0 and "`SIGNED` (Ed25519 key" in receipt.read_text(encoding="utf-8")
    assert "PRIVATE KEY" not in receipt.read_text(encoding="utf-8")
    rc, out = _verify(capsys, evidence, "--trusted-pubkey", pub, "--verify-receipt", str(receipt))
    assert rc == 0, out
    # The SIGNED claim can't be confirmed without a pinned key.
    rc, out = _verify(capsys, evidence, "--verify-receipt", str(receipt))
    assert rc == 1 and "[FAIL] receipt evidence-integrity claim" in out
    pem = tmp_path / "pub.pem"
    pem.write_bytes(ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub)).public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    assert _verify(capsys, evidence, "--trusted-pubkey", str(pem))[0] == 0


def test_attacker_resigning_with_own_key_fails(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    key, pub = _key(tmp_path)
    _, evidence, _ = _mint(repo, tmp_path, capsys, OK_CMD, "--sign-key", str(key))
    attacker, _ = _key(tmp_path, "attacker.pem")
    Path(str(evidence) + ".sig").write_bytes(qv.sign_evidence(evidence.read_bytes(), qv.load_signing_key(attacker)))
    rc, out = _verify(capsys, evidence, "--trusted-pubkey", pub)
    assert rc == 1 and "does NOT verify" in out


def test_pinned_key_makes_signature_mandatory(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, pub = _key(tmp_path)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    rc, out = _verify(capsys, evidence, "--trusted-pubkey", pub)
    assert rc == 1 and "[FAIL] evidence signature present" in out
    rc, out = _verify(capsys, evidence)
    assert rc == 0 and "[NOTE] signature not checked" in out


def test_signing_key_problems_fail_before_anything_runs(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    ev = tmp_path / "ev.json"
    loose, _ = _key(tmp_path, "loose.pem", mode=0o644)
    rc, _, err = _run(repo, capsys, "--test-cmd", OK_CMD, "--evidence-out", str(ev), "--sign-key", str(loose))
    assert rc == 2 and "readable by group/others" in err
    ec_path = tmp_path / "ec.pem"
    ec_path.write_bytes(ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    ec_path.chmod(0o600)
    rc, _, err = _run(repo, capsys, "--test-cmd", OK_CMD, "--evidence-out", str(ev), "--sign-key", str(ec_path))
    assert rc == 2 and "not an Ed25519" in err
    rc, _, err = _run(repo, capsys, "--test-cmd", OK_CMD, "--sign-key", str(ec_path))
    assert rc == 2 and "requires --evidence-out" in err
    assert not ev.exists()


def test_bad_trusted_key_spec_rejected(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    assert _verify(capsys, evidence, "--trusted-pubkey", "zz-not-a-key")[0] == 2


# ── CLI guard rails ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("extra", [
    ["--verify-receipt", "r.md", "--sign-key", "k.pem"], ["--verify-receipt", "r.md", "--evidence-out", "e.json"],
    ["--template", "--sign-key", "k.pem"], ["--verify-evidence", "e.json", "--sign-key", "k.pem"],
    ["--verify-receipt", "r.md", "--human-reviewed"],
])
def test_generation_flags_rejected_elsewhere(repo: Path, capsys: pytest.CaptureFixture[str], extra: list[str]) -> None:
    rc, out, err = _run(repo, capsys, *extra)
    assert rc == 2 and out == "" and "only when generating a receipt" in err


@pytest.mark.parametrize("extra", [
    ["--verify-receipt", "r.md", "--test-cmd", "pytest -q"], ["--rerun"], ["--trusted-pubkey", "00" * 32],
    ["--signature", "x.sig"], ["--snapshot", "x.tar"],
])
def test_verify_flags_rejected_elsewhere(repo: Path, capsys: pytest.CaptureFixture[str], extra: list[str]) -> None:
    rc, out, err = _run(repo, capsys, *extra)
    assert rc == 2 and out == "" and "only with --verify-evidence" in err


@pytest.mark.parametrize("extra", [
    ["--verify-receipt", "r.md", "--expose", "/opt"], ["--template", "--allow-network"],
    ["--verify-evidence", "e.json", "--pass-env", "X"], ["--verify-evidence", "e.json", "--test-cmd", "pytest"],
])
def test_run_flags_rejected_when_nothing_runs(repo: Path, capsys: pytest.CaptureFixture[str], extra: list[str]) -> None:
    rc, out, err = _run(repo, capsys, *extra)
    assert rc == 2 and out == "" and "only apply when tests run" in err


def test_stdout_redirected_into_repo_is_refused(repo: Path) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    with open(repo / "receipt.md", "w", encoding="utf-8") as fh:
        proc = subprocess.run([PY, str(SCRIPT), "--repo", str(repo), "--test-cmd", OK_CMD],
                              stdout=fh, stderr=subprocess.PIPE, text=True)
    assert proc.returncode == 2 and "stdout is a file inside the target repo" in proc.stderr


def test_evidence_inside_repo_or_unwritable_is_refused(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    rc, out, err = _run(repo, capsys, "--test-cmd", OK_CMD, "--evidence-out", str(repo / "ev.json"))
    assert rc == 2 and out == "" and "inside the target repo" in err
    rc, out, err = _run(repo, capsys, "--test-cmd", OK_CMD, "--evidence-out", str(tmp_path / "missing" / "ev.json"))
    assert rc == 2 and out == "" and "could not write evidence" in err


def test_non_git_directory_fails_cleanly(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, err = _run(tmp_path, capsys, "--test-cmd", OK_CMD)
    assert rc == 2 and out == "" and "Traceback" not in err
