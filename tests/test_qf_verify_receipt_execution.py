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


# ── Step 5: evidence can be re-checked by someone else ────────────────────────
import hashlib  # noqa: E402

OK_TEST = "from calc import add\n\ndef test_a():\n    assert add(1, 2) == 3\n"
OK_CMD = f"{PYTEST} test_ok.py"


def _mint(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], cmd: str = OK_CMD) -> tuple[int, Path, Path]:
    evidence = tmp_path / "evidence.json"
    rc, out, _ = _run(repo, capsys, "--test-cmd", cmd, "--evidence-out", str(evidence))
    receipt = tmp_path / "receipt.md"
    receipt.write_text(out, encoding="utf-8")
    return rc, evidence, receipt


def _verify(repo: Path, capsys: pytest.CaptureFixture[str], evidence: Path, *extra: str) -> tuple[int, str]:
    rc = qv.main(["--repo", str(repo), "--verify-evidence", str(evidence), *extra])
    out = capsys.readouterr()
    return rc, out.out + out.err


def test_receipt_lists_separate_claims_and_names_evidence(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    rc, evidence, receipt = _mint(repo, tmp_path, capsys)
    assert rc == 0
    text = receipt.read_text(encoding="utf-8")
    file_sha = hashlib.sha256(evidence.read_bytes()).hexdigest()
    assert f"`evidence-sha256:{file_sha}`" in text
    for claim in ("Source revision: `BOUND`", "Test execution: `PASS`", "Evidence integrity:",
                  "Independent verification: `NOT_DONE`", "Human review: `PENDING`"):
        assert claim in text


def test_evidence_round_trip_verifies(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, receipt = _mint(repo, tmp_path, capsys)
    rc, out = _verify(repo, capsys, evidence, "--verify-receipt", str(receipt))
    assert rc == 0, out
    assert "EVIDENCE VERIFIED (not re-run)" in out
    assert "[FAIL]" not in out


def test_rerun_requires_verifier_to_name_the_same_command(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    rc, out = _verify(repo, capsys, evidence, "--rerun")
    assert rc == 1 and "verifier's own --test-cmd equals the recorded command" in out
    rc, out = _verify(repo, capsys, evidence, "--rerun", "--test-cmd", f"{PY} -c pass")
    assert rc == 1
    rc, out = _verify(repo, capsys, evidence, "--rerun", "--test-cmd", OK_CMD)
    assert rc == 0, out
    assert "EVIDENCE VERIFIED (re-run matched)" in out


def test_tampered_output_fails(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    rec = json.loads(evidence.read_text(encoding="utf-8"))
    rec["test_run"]["stdout"] += "\nextra line\n"
    evidence.write_text(json.dumps(rec), encoding="utf-8")
    rc, out = _verify(repo, capsys, evidence)
    assert rc == 1
    assert "[FAIL] stdout hash recomputes" in out


def test_failing_run_evidence_does_not_verify(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_bad.py", "def test_x():\n    assert 1 == 2\n")
    rc, evidence, _ = _mint(repo, tmp_path, capsys, cmd=f"{PYTEST} test_bad.py")
    assert rc == 1
    rc, out = _verify(repo, capsys, evidence)
    assert rc == 1
    assert "[FAIL] re-derived test status is PASS" in out


def _forge_pass(evidence: Path) -> None:
    """Rewrite a FAIL record into an internally consistent PASS: every hash, count and
    status recomputed. Internal consistency alone can't catch this."""
    rec = json.loads(evidence.read_text(encoding="utf-8"))
    run = rec["test_run"]
    run["stdout"] = "=== 1 passed in 0.01s ===\n"
    run["stderr"] = ""
    run["stdout_sha256"] = hashlib.sha256(run["stdout"].encode()).hexdigest()
    run["stderr_sha256"] = hashlib.sha256(b"").hexdigest()
    run["exit_code"] = 0
    run["counts"] = qv.parse_test_counts(run["stdout"] + "\n")
    run["status"], run["reason"] = qv.classify_test_run(0, run["counts"])
    evidence.write_text(json.dumps(rec), encoding="utf-8")


def test_fully_forged_record_is_caught_by_receipt_and_by_rerun(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_bad.py", "def test_x():\n    assert 1 == 2\n")
    cmd = f"{PYTEST} test_bad.py"
    _, evidence, receipt = _mint(repo, tmp_path, capsys, cmd=cmd)
    _forge_pass(evidence)
    # Unsigned evidence on its own is only self-consistent — this is the documented limit.
    rc, out = _verify(repo, capsys, evidence)
    assert rc == 0
    # The receipt published at mint time no longer names this file …
    rc, out = _verify(repo, capsys, evidence, "--verify-receipt", str(receipt))
    assert rc == 1 and "[FAIL] receipt names this evidence file" in out
    # … and an independent re-run shows the real result.
    rc, out = _verify(repo, capsys, evidence, "--rerun", "--test-cmd", cmd)
    assert rc == 1 and "[FAIL] re-run on this machine: FAIL" in out


def test_source_change_after_minting_fails(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")
    rc, out = _verify(repo, capsys, evidence)
    assert rc == 1
    assert "[FAIL] source revision: working-tree diff matches recorded patch digest" in out


def test_garbage_and_old_schema_rejected(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    assert _verify(repo, capsys, bad)[0] == 1
    bad.write_text(json.dumps({"schema": "qf-verify-evidence/1"}), encoding="utf-8")
    rc, out = _verify(repo, capsys, bad)
    assert rc == 1 and f"[FAIL] schema is {qv.EVIDENCE_SCHEMA}" in out


# ── Ed25519 signatures over the evidence file ─────────────────────────────────
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ed25519, ec  # noqa: E402


def _key(tmp_path: Path, name: str = "signer.pem", mode: int = 0o600) -> tuple[Path, str]:
    key = ed25519.Ed25519PrivateKey.generate()
    path = tmp_path / name
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    path.chmod(mode)
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return path, raw.hex()


def _mint_signed(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], key: Path,
                 cmd: str = OK_CMD) -> tuple[int, Path, Path, str]:
    evidence = tmp_path / "evidence.json"
    rc, out, err = _run(repo, capsys, "--test-cmd", cmd, "--evidence-out", str(evidence), "--sign-key", str(key))
    receipt = tmp_path / "receipt.md"
    receipt.write_text(out, encoding="utf-8")
    return rc, evidence, receipt, err


def test_signed_evidence_verifies_under_pinned_key(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    key, pub = _key(tmp_path)
    rc, evidence, receipt, _ = _mint_signed(repo, tmp_path, capsys, key)
    assert rc == 0
    sig = Path(str(evidence) + ".sig")
    assert sig.is_file()
    assert "`SIGNED` (Ed25519 key" in receipt.read_text(encoding="utf-8")
    assert "PRIVATE KEY" not in receipt.read_text(encoding="utf-8")
    rc, out = _verify(repo, capsys, evidence, "--trusted-pubkey", pub, "--verify-receipt", str(receipt))
    assert rc == 0, out
    assert "[OK] Ed25519 signature verifies under pinned key" in out


def test_pem_public_key_file_is_accepted(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    key, pub = _key(tmp_path)
    _, evidence, _, _ = _mint_signed(repo, tmp_path, capsys, key)
    pem = tmp_path / "pub.pem"
    pem.write_bytes(ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub)).public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    rc, out = _verify(repo, capsys, evidence, "--trusted-pubkey", str(pem))
    assert rc == 0, out


def test_forged_record_fails_signature(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The internally consistent forgery from step 5 is now caught by the evidence alone."""
    _write(repo, "test_bad.py", "def test_x():\n    assert 1 == 2\n")
    key, pub = _key(tmp_path)
    _, evidence, _, _ = _mint_signed(repo, tmp_path, capsys, key, cmd=f"{PYTEST} test_bad.py")
    _forge_pass(evidence)
    rc, out = _verify(repo, capsys, evidence, "--trusted-pubkey", pub)
    assert rc == 1
    assert "[FAIL] Ed25519 signature does NOT verify under pinned key" in out


def test_attacker_resigning_with_own_key_fails(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Replacing the .sig (including its embedded public key) doesn't help: only the pinned key counts."""
    _write(repo, "test_ok.py", OK_TEST)
    key, pub = _key(tmp_path)
    _, evidence, _, _ = _mint_signed(repo, tmp_path, capsys, key)
    attacker_key, _ = _key(tmp_path, "attacker.pem")
    sig = Path(str(evidence) + ".sig")
    sig.write_bytes(qv.sign_evidence(evidence.read_bytes(), qv.load_signing_key(attacker_key)))
    rc, out = _verify(repo, capsys, evidence, "--trusted-pubkey", pub)
    assert rc == 1 and "does NOT verify" in out


def test_pinned_key_makes_signature_mandatory(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, pub = _key(tmp_path)
    _, evidence, _ = _mint(repo, tmp_path, capsys)  # unsigned
    rc, out = _verify(repo, capsys, evidence, "--trusted-pubkey", pub)
    assert rc == 1 and "[FAIL] evidence signature present" in out


def test_unpinned_verification_says_signature_not_checked(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    key, _ = _key(tmp_path)
    _, evidence, _, _ = _mint_signed(repo, tmp_path, capsys, key)
    rc, out = _verify(repo, capsys, evidence)
    assert rc == 0
    assert "[NOTE] signature not checked" in out


def test_signing_key_problems_fail_before_tests_run(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    marker = tmp_path / "ran"
    _write(repo, "touch.py", f"open({str(marker)!r}, 'w').close()\nprint('1 passed')\n")
    cmd = f"{PY} touch.py"
    loose, _ = _key(tmp_path, "loose.pem", mode=0o644)
    ev = tmp_path / "ev.json"
    rc, _, err = _run(repo, capsys, "--test-cmd", cmd, "--evidence-out", str(ev), "--sign-key", str(loose))
    assert rc == 2 and "readable by group/others" in err
    ec_path = tmp_path / "ec.pem"
    ec_path.write_bytes(ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    ec_path.chmod(0o600)
    rc, _, err = _run(repo, capsys, "--test-cmd", cmd, "--evidence-out", str(ev), "--sign-key", str(ec_path))
    assert rc == 2 and "not an Ed25519" in err
    rc, _, err = _run(repo, capsys, "--test-cmd", cmd, "--sign-key", str(ec_path))
    assert rc == 2 and "requires --evidence-out" in err
    rc, _, err = _run(repo, capsys, "--test-cmd", cmd, "--evidence-out", str(ev), "--sign-key", str(tmp_path / "missing.pem"))
    assert rc == 2 and "not found" in err
    assert not marker.exists()  # no test command ran in any of these cases
    assert not ev.exists()


def test_bad_trusted_key_spec_rejected(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    rc, out = _verify(repo, capsys, evidence, "--trusted-pubkey", "zz-not-a-key")
    assert rc == 2


# ── Review fixes (code-review of qf-prov-01..fix/qf-verify-receipt-real-exec) ──
import time as _time  # noqa: E402


# R1: untracked files (where new tests usually live) are bound by the digest
def test_r1_swapping_untracked_test_file_after_minting_fails(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, receipt = _mint(repo, tmp_path, capsys)
    _write(repo, "test_ok.py", "def test_x():\n    pass\n")
    rc, out = _verify(repo, capsys, evidence)
    assert rc == 1 and "[FAIL] source revision: working-tree diff matches" in out
    assert qv.main(["--repo", str(repo), "--verify-receipt", str(receipt)]) == 1
    capsys.readouterr()


def test_r1_bytecode_caches_are_not_bound(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    (repo / "__pycache__").mkdir(exist_ok=True)
    (repo / "__pycache__" / "x.cpython-314.pyc").write_bytes(b"\0")
    assert _verify(repo, capsys, evidence)[0] == 0


# R2: the verifier's --base decides which revision is checked, not the evidence file
def test_r2_evidence_cannot_choose_its_own_base_ref(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    commit1 = _git(repo, "rev-parse", "HEAD")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "same content, new commit")
    rec = json.loads(evidence.read_text(encoding="utf-8"))
    rec["base_ref"] = commit1
    evidence.write_text(json.dumps(rec), encoding="utf-8")
    rc, out = _verify(repo, capsys, evidence)
    assert rc == 1 and "[FAIL] source revision: repo is at recorded commit" in out


# R3: an edited receipt no longer verifies against its evidence
def test_r3_edited_receipt_test_status_fails(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, receipt = _mint(repo, tmp_path, capsys)
    text = receipt.read_text(encoding="utf-8")
    assert "`1` passed" in text
    receipt.write_text(text.replace("`1` passed", "`250` passed"), encoding="utf-8")
    rc, out = _verify(repo, capsys, evidence, "--verify-receipt", str(receipt))
    assert rc == 1 and "[FAIL] receipt Test Status line matches the evidence" in out


# R4: a test command that rewrites the tree it is testing fails closed
def test_r4_test_command_modifying_tracked_files_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "rewrite.py", "open('calc.py', 'w').write('def add(a, b):\\n    return 0\\n')\nprint('1 passed')\n")
    rc, out, err = _run(repo, capsys, "--test-cmd", f"{PY} rewrite.py")
    assert rc == 1
    assert "modified the worktree" in err
    assert "`PASS`" not in out


# R5: a non-strict xpass is not a failure
def test_r5_non_strict_xpass_is_pass(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_x.py", "import pytest\n\ndef test_ok():\n    assert True\n\n@pytest.mark.xfail(strict=False)\ndef test_xp():\n    assert True\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PYTEST} test_x.py")
    assert rc == 0, out
    assert "**Test Status:** `PASS`" in out


# R6: counts come from the runner's final summary line only
def test_r6_counts_only_from_final_summary_line() -> None:
    assert qv.parse_test_counts("captured: 2 failed\n=== 10 passed in 1s ===\n")["failed"] == 0
    assert qv.parse_test_counts("=== 10 passed in 1s ===\n", "plugin: 0 passed\n")["passed"] == 10
    # ANSI colour codes don't hide the summary
    assert qv.parse_test_counts("\x1b[32m=== 3 passed in 0.1s ===\x1b[0m\n")["passed"] == 3


def test_r6_captured_failure_text_does_not_fail_clean_run(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "noisy.py", "print('log: 2 failed earlier, recovered')\nprint('=== 4 passed in 0.1s ===')\n")
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} noisy.py")
    assert rc == 0, out


# R7: an escaped background process can't hang qf-verify
_DAEMON = (
    "import subprocess, sys\n"
    "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)\n"
    "print('=== 1 passed in 0.1s ===', flush=True)\n"
)


def test_r7_escaped_daemon_does_not_block_a_finished_run(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "daemon.py", _DAEMON)
    t0 = _time.monotonic()
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} daemon.py", "--test-timeout", "30")
    assert _time.monotonic() - t0 < 15
    assert rc == 0 and "**Test Status:** `PASS`" in out


def test_r7_timeout_with_escaped_daemon_ends_incomplete(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "daemon_slow.py", _DAEMON + "import time\ntime.sleep(60)\n")
    t0 = _time.monotonic()
    rc, out, _ = _run(repo, capsys, "--test-cmd", f"{PY} daemon_slow.py", "--test-timeout", "1")
    assert _time.monotonic() - t0 < 15
    assert rc == 1 and "**Test Status:** `INCOMPLETE`" in out


# R8: no receipt is printed unless its evidence file was written
def test_r8_unwritable_evidence_prints_no_receipt(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    rc, out, err = _run(repo, capsys, "--test-cmd", OK_CMD, "--evidence-out", str(tmp_path / "missing" / "ev.json"))
    assert rc == 2 and out == "" and "could not write evidence" in err


def test_r8_evidence_inside_target_repo_refused(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    rc, out, err = _run(repo, capsys, "--test-cmd", OK_CMD, "--evidence-out", str(repo / "ev.json"))
    assert rc == 2 and out == "" and "inside the target repo" in err


# R9: wrapped git/gh invocations are refused too (best-effort; isolation is the real guard)
@pytest.mark.parametrize("cmd", ["env git push origin main", "sh -c 'gh pr create --fill'", "bash -c 'cd . && git commit -am x'"])
def test_r9_wrapped_git_and_gh_refused(repo: Path, capsys: pytest.CaptureFixture[str], cmd: str) -> None:
    rc, out, err = _run(repo, capsys, "--test-cmd", cmd)
    assert rc == 2 and out == "" and "refusing" in err


def test_r9_names_merely_containing_git_are_allowed() -> None:
    qv._refuse_publishing_commands(["python3", "-m", "pytest", "-k", "github_api"])  # does not raise


# R10: flags that would be silently ignored are rejected; template claims nothing
def test_r10_template_scope_claims_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    qv.main(["--template"])
    scope = [ln for ln in capsys.readouterr().out.splitlines() if "**Scope:**" in ln][0]
    assert "pytest" not in scope and "executed" not in scope


@pytest.mark.parametrize(
    "extra",
    [
        ["--verify-receipt", "r.md", "--test-cmd", "pytest -q"],
        ["--rerun"],
        ["--trusted-pubkey", "00" * 32],
        ["--signature", "x.sig"],
    ],
)
def test_r10_ignored_flags_are_rejected(repo: Path, capsys: pytest.CaptureFixture[str], extra: list[str]) -> None:
    rc, out, err = _run(repo, capsys, *extra)
    assert rc == 2 and out == ""
    assert "only with --verify-evidence" in err


# ── Second review (758c825..4207b0f) ──────────────────────────────────────────
SCRIPT = REPO_ROOT / "scripts" / "qf_verify_receipt.py"


# S1: a receipt redirected into the repo can't silently bind its own (empty) file
def test_s1_stdout_redirected_into_repo_is_refused(repo: Path) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    with open(repo / "receipt.md", "w", encoding="utf-8") as fh:
        proc = subprocess.run([PY, str(SCRIPT), "--repo", str(repo), "--test-cmd", OK_CMD],
                              stdout=fh, stderr=subprocess.PIPE, text=True)
    assert proc.returncode == 2
    assert "stdout is a file inside the target repo" in proc.stderr


# S2: malformed evidence fails closed instead of crashing
@pytest.mark.parametrize("bad_run", [
    {"stdout": "", "stderr": ""},
    {"stdout": "", "stderr": "", "counts": "nope", "command": 5, "tool_versions": [], "status": "PASS", "reason": "x"},
])
def test_s2_malformed_evidence_with_receipt_fails_closed(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], bad_run: dict
) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, receipt = _mint(repo, tmp_path, capsys)
    rec = json.loads(evidence.read_text(encoding="utf-8"))
    rec["test_run"] = bad_run
    evidence.write_text(json.dumps(rec), encoding="utf-8")
    rc, out = _verify(repo, capsys, evidence, "--verify-receipt", str(receipt))
    assert rc == 1 and "[FAIL]" in out


# S3/#10: files the test run creates are recorded, not bound — and can't hide new code
_MAKES_ARTIFACTS = (
    "import os\n"
    "os.makedirs('.hypothesis/examples', exist_ok=True)\n"
    "open('.hypothesis/examples/a', 'w').write('x')\n"
    "open('junit.xml', 'w').write('<testsuite/>')\n"
    "print('=== 1 passed in 0.1s ===')\n"
)


def test_s3_run_created_artifacts_do_not_block_a_pass(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "artifacts.py", _MAKES_ARTIFACTS)
    rc, evidence, receipt = _mint(repo, tmp_path, capsys, cmd=f"{PY} artifacts.py")
    assert rc == 0, receipt.read_text(encoding="utf-8")
    text = receipt.read_text(encoding="utf-8")
    assert "**Run Outputs:**" in text and "junit.xml" in text
    rec = json.loads(evidence.read_text(encoding="utf-8"))
    assert sorted(o["path"] for o in rec["run_outputs"]) == [".hypothesis/examples/a", "junit.xml"]
    assert qv.main(["--repo", str(repo), "--verify-receipt", str(receipt)]) == 0
    capsys.readouterr()
    assert _verify(repo, capsys, evidence, "--verify-receipt", str(receipt))[0] == 0
    # A run output's content is not bound (a re-run may rewrite it) …
    _write(repo, "junit.xml", "<testsuite tests='2'/>")
    assert _verify(repo, capsys, evidence)[0] == 0


def test_s3_new_file_after_run_is_not_hidden_by_outputs(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "artifacts.py", _MAKES_ARTIFACTS)
    _, evidence, receipt = _mint(repo, tmp_path, capsys, cmd=f"{PY} artifacts.py")
    _write(repo, "conftest.py", "import pytest\n")
    assert _verify(repo, capsys, evidence)[0] == 1
    assert qv.main(["--repo", str(repo), "--verify-receipt", str(receipt)]) == 1
    capsys.readouterr()


def test_s3_run_creating_source_files_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "gen.py", "open('conftest.py', 'w').write('x = 1\\n')\nprint('=== 1 passed in 0.1s ===')\n")
    rc, out, err = _run(repo, capsys, "--test-cmd", f"{PY} gen.py")
    assert rc == 1 and "created source file" in err and "`PASS`" not in out


def test_s3_run_modifying_existing_untracked_file_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "data.txt", "before\n")
    _write(repo, "mod.py", "open('data.txt', 'w').write('after\\n')\nprint('=== 1 passed in 0.1s ===')\n")
    rc, _, err = _run(repo, capsys, "--test-cmd", f"{PY} mod.py")
    assert rc == 1 and "modified the worktree" in err


# S4: generation-only flags are rejected in verify/template modes
@pytest.mark.parametrize("extra", [
    ["--verify-receipt", "r.md", "--sign-key", "k.pem"],
    ["--verify-receipt", "r.md", "--evidence-out", "e.json"],
    ["--template", "--sign-key", "k.pem"],
    ["--template", "--evidence-out", "e.json"],
    ["--verify-evidence", "e.json", "--sign-key", "k.pem"],
    ["--verify-receipt", "r.md", "--human-reviewed"],
])
def test_s4_generation_flags_rejected_in_other_modes(repo: Path, capsys: pytest.CaptureFixture[str], extra: list[str]) -> None:
    rc, out, err = _run(repo, capsys, *extra)
    assert rc == 2 and out == "" and "only when generating a receipt" in err


# S5: the receipt's SIGNED claim must match a verified signature under the pinned key
def test_s5_fake_signed_claim_fails(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, receipt = _mint(repo, tmp_path, capsys)  # unsigned
    text = receipt.read_text(encoding="utf-8")
    assert "`UNSIGNED`" in text
    receipt.write_text(text.replace("`UNSIGNED`", "`SIGNED` (Ed25519 key `deadbeefdeadbeef`)"), encoding="utf-8")
    rc, out = _verify(repo, capsys, evidence, "--verify-receipt", str(receipt))
    assert rc == 1 and "[FAIL] receipt evidence-integrity claim" in out


def test_s5_signed_receipt_without_pinned_key_cannot_confirm_claim(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(repo, "test_ok.py", OK_TEST)
    key, pub = _key(tmp_path)
    _, evidence, receipt, _ = _mint_signed(repo, tmp_path, capsys, key)
    rc, out = _verify(repo, capsys, evidence, "--verify-receipt", str(receipt))
    assert rc == 1 and "[FAIL] receipt evidence-integrity claim" in out
    assert _verify(repo, capsys, evidence, "--verify-receipt", str(receipt), "--trusted-pubkey", pub)[0] == 0


# S6: machine-local ignore rules don't decide what is bound
@pytest.mark.parametrize("where", ["excludesfile", "info_exclude"])
def test_s6_local_ignore_rules_do_not_unbind_files(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], where: str
) -> None:
    if where == "excludesfile":
        ignore = tmp_path / "global_ignore"
        ignore.write_text("helper_local.py\n", encoding="utf-8")
        _git(repo, "config", "core.excludesFile", str(ignore))
    else:
        (repo / ".git" / "info").mkdir(exist_ok=True)
        (repo / ".git" / "info" / "exclude").write_text("helper_local.py\n", encoding="utf-8")
    _write(repo, "helper_local.py", "X = 1\n")
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    _write(repo, "helper_local.py", "X = 2\n")
    assert _verify(repo, capsys, evidence)[0] == 1


# S7: --rerun re-checks the tree after its own run
def test_s7_rerun_that_modifies_tree_fails(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    marker = tmp_path / "second_run"
    _write(repo, "flaky.py",
           f"import os\nif os.path.exists({str(marker)!r}):\n"
           "    open('calc.py', 'a').write('# touched\\n')\n"
           "print('=== 1 passed in 0.1s ===')\n")
    cmd = f"{PY} flaky.py"
    rc, evidence, _ = _mint(repo, tmp_path, capsys, cmd=cmd)
    assert rc == 0
    marker.write_text("x", encoding="utf-8")
    rc, out = _verify(repo, capsys, evidence, "--rerun", "--test-cmd", cmd)
    assert rc == 1 and "[FAIL] re-run left the worktree unchanged" in out


# S8: a sourceless top-level .pyc is importable, so it stays bound
def test_s8_top_level_pyc_is_bound(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "helper.pyc").write_bytes(b"\x00one")
    _write(repo, "test_ok.py", OK_TEST)
    _, evidence, _ = _mint(repo, tmp_path, capsys)
    (repo / "helper.pyc").write_bytes(b"\x00two")
    assert _verify(repo, capsys, evidence)[0] == 1


@pytest.mark.parametrize("flag", ["--lf", "--last-failed", "--ff", "--failed-first", "--sw", "--stepwise"])
def test_s8_cache_dependent_selection_flags_refused(flag: str) -> None:
    with pytest.raises(ValueError, match="depends on the unbound pytest cache"):
        qv._refuse_publishing_commands([PY, "-m", "pytest", flag])


# S9: the tripwire no longer refuses ordinary commands that merely mention git
@pytest.mark.parametrize("argv", [
    ["pytest", "-k", "git"], ["pytest", "-k", "not git"], ["pytest", "tests/git"],
    ["pytest", "--rootdir=/src/gh"], [PY, "-m", "pytest", "tests/test_git.py"],
])
def test_s9_mentions_of_git_are_allowed(argv: list[str]) -> None:
    qv._refuse_publishing_commands(argv)


@pytest.mark.parametrize("argv", [
    ["git", "push"], ["/usr/bin/gh", "pr", "create"], ["env", "FOO=1", "git", "push"],
    ["nice", "-n", "5", "gh", "pr", "create"], ["sh", "-c", "pytest && git push"],
    ["bash", "-c", "cd . && /usr/bin/git commit -am x"], ["bash", "-lc", "$(git push)"],
])
def test_s9_real_git_invocations_still_refused(argv: list[str]) -> None:
    with pytest.raises(ValueError, match="git/gh"):
        qv._refuse_publishing_commands(argv)


# S10: the process group is killed only while the leader is still unreaped (no PID reuse)
@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")
def test_s10_killpg_happens_before_leader_is_reaped(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bool] = []
    real_killpg = qv.os.killpg

    def spy(pgid: int, sig: int) -> None:
        calls.append(Path(f"/proc/{pgid}").exists())  # leader still a (zombie) process?
        real_killpg(pgid, sig)

    monkeypatch.setattr(qv.os, "killpg", spy)
    _write(repo, "quick.py", "print('=== 1 passed in 0.1s ===')\n")
    run = qv.run_test_command([PY, "quick.py"], repo, timeout_s=30)
    assert run["status"] == "PASS"
    assert calls and all(calls)
