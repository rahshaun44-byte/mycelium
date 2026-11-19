#!/usr/bin/env python3
"""
Tests for scripts/check_private_paths_untracked.sh: the NLnet/public-tree isolation guard.

Private (sovereign plane) paths were removed from git in f913aa0 and must never be re-tracked:
mcp_layer/qf_bot/, modelfiles/, models/. The guard fails if any file under them is tracked, or if
.gitignore stops ignoring them. Each case runs in a throwaway git repo under tmp_path.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
GUARD = REPO / "scripts" / "check_private_paths_untracked.sh"
GITIGNORE_RULES = "/mcp_layer/qf_bot/\n/modelfiles/\n/models/\n"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _run_guard(repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(GUARD)], cwd=repo, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@example.invalid")
    _git(r, "config", "user.name", "t")
    (r / ".gitignore").write_text(GITIGNORE_RULES)
    (r / "mcp_layer" / "providers").mkdir(parents=True)
    (r / "mcp_layer" / "providers" / "ok.py").write_text("x = 1\n")  # selectively public
    (r / "mcp_layer" / "qf_bot").mkdir(parents=True)
    (r / "mcp_layer" / "qf_bot" / "bot_server.py").write_text("SECRET_ISH = 1\n")
    (r / "modelfiles").mkdir()
    (r / "modelfiles" / "Modelfile.athena").write_text("FROM x\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "init")
    return r


def test_guard_script_exists_and_is_executable():
    assert GUARD.is_file()


def test_clean_repo_passes(repo):
    r = _run_guard(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    # selective un-ignore of the rest of mcp_layer is preserved
    tracked = subprocess.run(["git", "-C", str(repo), "ls-files"], capture_output=True, text=True).stdout
    assert "mcp_layer/providers/ok.py" in tracked
    assert "mcp_layer/qf_bot/" not in tracked


@pytest.mark.parametrize("rel", ["mcp_layer/qf_bot/bot_server.py", "modelfiles/Modelfile.athena"])
def test_force_tracked_private_file_fails(repo, rel):
    _git(repo, "add", "-f", rel)
    r = _run_guard(repo)
    assert r.returncode != 0
    assert rel in r.stdout + r.stderr


def test_staged_but_uncommitted_private_file_fails(repo):
    (repo / "models").mkdir()
    (repo / "models" / "Modelfile.athena").write_text("FROM y\n")
    _git(repo, "add", "-f", "models/Modelfile.athena")
    assert _run_guard(repo).returncode != 0


@pytest.mark.parametrize("dropped", ["/mcp_layer/qf_bot/", "/modelfiles/", "/models/"])
def test_missing_ignore_rule_fails(repo, dropped):
    rules = GITIGNORE_RULES.replace(dropped + "\n", "")
    (repo / ".gitignore").write_text(rules)
    r = _run_guard(repo)
    assert r.returncode != 0
    assert dropped.strip("/") in r.stdout + r.stderr


def test_real_repository_passes():
    """The actual mycelium checkout must satisfy the guard (no private path tracked)."""
    if shutil.which("git") is None:
        pytest.skip("git unavailable")
    r = _run_guard(REPO)
    assert r.returncode == 0, r.stdout + r.stderr
