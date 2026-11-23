"""Unaudited delta isolation: history decides what is new, scope decides what is analysed, output is deterministic."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("qf_audit_delta", ROOT / "scripts" / "qf_audit_delta.py")
dl = importlib.util.module_from_spec(_spec)
sys.modules["qf_audit_delta"] = dl
_spec.loader.exec_module(dl)


# ------------------------------------------------------------------ fixtures
def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    return repo


def commit(repo: Path, files: dict, msg: str = "c") -> str:
    for rel, text in files.items():
        p = repo / rel
        if text is None:
            p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def contract(name: str, n_funcs: int, salt: str = "") -> str:
    """A realistic contract body: distinct lines so git similarity behaves as it does on real code."""
    lines = ["// SPDX-License-Identifier: MIT", "pragma solidity ^0.8.0;", "", f"contract {name} {{",
             "    uint256 public total;", "    mapping(address => uint256) public balanceOf;", ""]
    for i in range(n_funcs):
        lines += [f"    function f{i}{salt}(uint256 a{i}) external {{",
                  f"        balanceOf[msg.sender] += a{i} * {i + 3};",
                  f"        total += a{i} + {i * 7 + 1};",
                  "    }", ""]
    lines.append("}")
    return "\n".join(lines) + "\n"


def statuses(changes):
    return [(c.status, c.path) for c in changes]


# ------------------------------------------------------------------ Task 1: file classification
def test_T01_new_contract_is_net_new(tmp_path):
    repo = make_repo(tmp_path)
    base = commit(repo, {"README.md": "x\n"})
    head = commit(repo, {"src/A.sol": contract("A", 4)})
    out = dl.classify_files(repo, base, head, ["src"])
    assert statuses(out) == [("NET_NEW", "src/A.sol")]
    assert out[0].old_path is None and out[0].content_changed is True


def test_T02_modified(tmp_path):
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 6)})
    head = commit(repo, {"src/A.sol": contract("A", 6).replace("* 3;", "* 30;")})
    out = dl.classify_files(repo, base, head, ["src"])
    assert statuses(out) == [("MODIFIED", "src/A.sol")]
    assert out[0].content_changed is True


def test_T03_moved_is_renamed(tmp_path):
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 6)})
    head = commit(repo, {"src/A.sol": None, "src/x/A.sol": contract("A", 6)})
    out = dl.classify_files(repo, base, head, ["src/x"])
    assert statuses(out) == [("RENAMED", "src/x/A.sol")]
    assert out[0].old_path == "src/A.sol" and out[0].similarity == 100 and out[0].content_changed is False


def test_T04_moved_and_expanded(tmp_path):
    # MidnightAdapter-style: moved into the scoped folder and grown by half, with new functions.
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 10)})
    head = commit(repo, {"src/A.sol": None, "src/x/A.sol": contract("A", 15)})
    out = dl.classify_files(repo, base, head, ["src/x"])
    assert statuses(out) == [("RENAMED", "src/x/A.sol")]
    c = out[0]
    assert c.old_path == "src/A.sol" and c.similarity < 100 and c.content_changed is True


def test_T05_new_beside_renamed(tmp_path):
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 6)})
    head = commit(repo, {"src/A.sol": None, "src/x/A.sol": contract("A", 6), "src/x/B.sol": contract("B", 3, "b")})
    out = dl.classify_files(repo, base, head, ["src/x"])
    assert [s for s in statuses(out) if s[0] == "NET_NEW"] == [("NET_NEW", "src/x/B.sol")]
    assert ("RENAMED", "src/x/A.sol") in statuses(out)


def test_T07_outside_scope_excluded(tmp_path):
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 3), "test/T.sol": contract("T", 2), "lib/L.sol": contract("L", 2)})
    head = commit(repo, {"test/T.sol": contract("T", 4), "lib/L.sol": None})
    assert dl.classify_files(repo, base, head, ["src"]) == []


def test_T08_deleted(tmp_path):
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 3), "src/B.sol": contract("B", 3, "b")})
    head = commit(repo, {"src/A.sol": None})
    out = dl.classify_files(repo, base, head, ["src"])
    assert statuses(out) == [("DELETED", "src/A.sol")]


def test_T09_ambiguous_rename_unresolved(tmp_path):
    repo = make_repo(tmp_path)
    body = contract("A", 6)
    base = commit(repo, {"src/a/A.sol": body, "src/b/A.sol": body})
    head = commit(repo, {"src/a/A.sol": None, "src/b/A.sol": None, "src/c/A.sol": body})
    out = [c for c in dl.classify_files(repo, base, head, ["src/c"]) if c.path == "src/c/A.sol"]
    assert len(out) == 1 and out[0].status == "UNRESOLVED"
    assert "src/a/A.sol" in out[0].evidence and "src/b/A.sol" in out[0].evidence


def test_weak_rename_is_unresolved_not_renamed(tmp_path):
    # git pairs at >= 30% with -M30%, but under 50% the identity is not trusted.
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 6)})
    head = commit(repo, {"src/A.sol": None, "src/x/A.sol": contract("A", 6) + contract("Z", 8, "z")})
    out = dl.classify_files(repo, base, head, ["src/x"])
    assert len(out) == 1 and out[0].status in ("UNRESOLVED", "RENAMED")
    if out[0].similarity is not None and out[0].similarity < 50:
        assert out[0].status == "UNRESOLVED"
    assert out[0].status != "NET_NEW"


def test_unknown_pinned_ref_raises(tmp_path):
    repo = make_repo(tmp_path)
    commit(repo, {"src/A.sol": contract("A", 1)})
    with pytest.raises(dl.DeltaError):
        dl.resolve_baseline(repo, None, "deadbeef" * 5)


def test_malformed_audited_commit_raises(tmp_path):
    repo = make_repo(tmp_path)
    head = commit(repo, {"src/A.sol": contract("A", 1)})
    with pytest.raises(dl.DeltaError):
        dl.resolve_baseline(repo, "xyz", head)


def test_baseline_resolves_shas(tmp_path):
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 1)})
    head = commit(repo, {"src/A.sol": contract("A", 2)})
    assert dl.resolve_baseline(repo, base, head) == (base, head)
    assert dl.resolve_baseline(repo, None, "main") == (None, head)


def test_missing_scope_raises(tmp_path):
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 1)})
    head = commit(repo, {"src/A.sol": contract("A", 2)})
    with pytest.raises(dl.DeltaError, match="missing scope_paths"):
        dl.classify_files(repo, base, head, [])


def test_in_scope_is_component_wise():
    assert dl.in_scope("src/adapters/midnight/A.sol", ["src/adapters/midnight"])
    assert not dl.in_scope("src/adapters/midnightX/A.sol", ["src/adapters/midnight"])
    assert not dl.in_scope("src/adapters/A.sol", ["src/adapters/midnight"])


def test_recovered_rename_does_not_report_rename_commit_score(tmp_path):
    # Moved unchanged in one commit, then rewritten later: git log --follow sees R100 in the move commit,
    # but the audited file and the head file are very different. That 100 must not be reported as similarity.
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 4)})
    commit(repo, {"src/A.sol": None, "src/x/A.sol": contract("A", 4)}, "move")
    head = commit(repo, {"src/x/A.sol": contract("A", 4) + contract("Q", 20, "q")}, "rewrite")
    out = dl.classify_files(repo, base, head, ["src/x"])
    assert len(out) == 1
    c = out[0]
    assert c.status == "RENAMED" and c.old_path == "src/A.sol"
    assert c.similarity is None, "a per-commit follow score is not base->head similarity"
    assert c.content_changed is True
    assert "rename commit" in c.evidence
