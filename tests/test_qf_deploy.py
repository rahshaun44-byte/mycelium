"""Tests for scripts/qf_deploy.sh unified OPA-gated deploy & rollback wrapper."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "qf_deploy.sh"


def _run(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=str(REPO_ROOT),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _base_env(tmp_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["QF_DEPLOY_AUDIT_LOG"] = str(tmp_path / "audit.jsonl")
    env["QF_DEPLOY_STATE_FILE"] = str(tmp_path / "state.json")
    return env


def test_verify_gate_passes(tmp_path: Path) -> None:
    res = _run(["verify", "--ci"], _base_env(tmp_path))
    assert res.returncode == 0, res.stderr + res.stdout
    assert "[PASS] Pre-deploy verification gate passed." in res.stdout


def test_deploy_and_rollback_hash_chain_and_state(tmp_path: Path) -> None:
    env = _base_env(tmp_path)

    r1 = _run(["deploy", "1.0.10-abc1234", "--ci"], env)
    assert r1.returncode == 0, r1.stderr + r1.stdout

    r2 = _run(["deploy", "1.0.11-def5678", "--ci"], env)
    assert r2.returncode == 0, r2.stderr + r2.stdout

    r3 = _run(
        ["rollback", "1.0.10-abc1234", "--from", "1.0.11-def5678", "--reason", "validation-alert", "--ci"],
        env,
    )
    assert r3.returncode == 0, r3.stderr + r3.stdout

    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["current_version"] == "1.0.10-abc1234"
    assert state["previous_version"] == "1.0.11-def5678"
    assert state["last_action"] == "rollback"

    status = _run(["status"], env)
    assert status.returncode == 0, status.stderr + status.stdout
    assert "3 entries verified (SHA-256 chain intact" in status.stdout


def test_dry_run_does_not_mutate_active_state(tmp_path: Path) -> None:
    env = _base_env(tmp_path)
    res = _run(["deploy", "1.0.99-dryrun", "--ci", "--dry-run"], env)
    assert res.returncode == 0, res.stderr + res.stdout
    assert not (tmp_path / "state.json").exists()
    assert (tmp_path / "audit.jsonl").exists()


def test_rejects_invalid_version(tmp_path: Path) -> None:
    res = _run(["deploy", "bad version; rm -rf /", "--ci"], _base_env(tmp_path))
    assert res.returncode == 2
    assert "Invalid version identifier" in res.stderr


def test_status_detects_tampered_audit_log(tmp_path: Path) -> None:
    env = _base_env(tmp_path)
    assert _run(["deploy", "1.0.1-aaa", "--ci"], env).returncode == 0
    audit_path = tmp_path / "audit.jsonl"
    rec = json.loads(audit_path.read_text(encoding="utf-8").strip())
    rec["target_version"] = "9.9.9-tampered"
    audit_path.write_text(json.dumps(rec) + "\n", encoding="utf-8")

    status = _run(["status"], env)
    assert status.returncode != 0
    assert "tampered" in status.stderr
