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


# ------------------------------------------------------------------ Task 2: AST-backed function ranking
needs_solc = pytest.mark.skipif(dl.find_solc("pragma solidity ^0.8.0;") is None, reason="no svm solc installed")

BASE_SRC = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

interface IERC20 { function transfer(address to, uint256 v) external returns (bool); }

contract C {
    uint256 public x;
    address public owner;
    event E(uint256 v);

    function setX() internal {
        x = 1;
    }

    function guarded() external {
        x += 0;
    }

    function pay(address t, address a) external {
        IERC20(t).transfer(a, 1);
    }

    function viewIt() external view returns (uint256) {
        return x * 2;
    }

    function notify(uint256 v) external {
        emit E(v);
    }

    function f(uint a) external {
        a;
    }

    function f(address a) external {
        a;
    }
}
"""


def _rank(tmp_path, base_src, head_src, path="src/C.sol"):
    repo = make_repo(tmp_path)
    base = commit(repo, {path: base_src})
    head = commit(repo, {path: head_src})
    fc = [c for c in dl.classify_files(repo, base, head, ["src"]) if c.path == path][0]
    return dl.rank_file(repo, base, head, fc)


def _only(ranked):
    assert len(ranked) == 1, [(r.signature, r.priority) for r in ranked]
    return ranked[0]


@needs_solc
def test_new_external_function_is_P0(tmp_path):
    head = BASE_SRC.replace("    function f(uint a)", "    function brandNew() external {\n        x = 9;\n    }\n\n    function f(uint a)")
    ranked, reason = _rank(tmp_path, BASE_SRC, head)
    r = _only(ranked)
    assert reason is None and r.signature == "brandNew()" and r.priority == "P0" and r.change == "NEW"


@needs_solc
def test_modified_state_write_is_P1(tmp_path):
    r = _only(_rank(tmp_path, BASE_SRC, BASE_SRC.replace("x = 1;", "x = 2;"))[0])
    assert r.signature == "setX()" and r.priority == "P1" and r.change == "MODIFIED" and "state_write" in r.signals


@needs_solc
def test_modified_msg_sender_check_is_P1(tmp_path):
    head = BASE_SRC.replace("        x += 0;", "        require(msg.sender == address(0x1));\n        x += 0;")
    r = _only(_rank(tmp_path, BASE_SRC, head)[0])
    assert r.signature == "guarded()" and r.priority == "P1" and "auth" in r.signals


@needs_solc
def test_modified_interface_call_is_P2(tmp_path):
    r = _only(_rank(tmp_path, BASE_SRC, BASE_SRC.replace("transfer(a, 1)", "transfer(a, 2)"))[0])
    assert r.signature == "pay(address,address)" and r.priority == "P2" and "external_call" in r.signals


@needs_solc
def test_modified_view_is_P3(tmp_path):
    r = _only(_rank(tmp_path, BASE_SRC, BASE_SRC.replace("return x * 2;", "return x * 3;"))[0])
    assert r.signature == "viewIt()" and r.priority == "P3"


@needs_solc
def test_event_only_change_is_P4(tmp_path):
    r = _only(_rank(tmp_path, BASE_SRC, BASE_SRC.replace("emit E(v);", "emit E(v + 1);"))[0])
    assert r.signature == "notify(uint256)" and r.priority == "P4"


@needs_solc
def test_line_growth_alone_is_not_risk(tmp_path):
    comments = "".join(f"        // note {i}\n" for i in range(40))
    r = _only(_rank(tmp_path, BASE_SRC, BASE_SRC.replace("        emit E(v);\n", comments + "        emit E(v);\n"))[0])
    assert r.signature == "notify(uint256)" and r.priority == "P4"


@needs_solc
def test_overloads_ranked_separately(tmp_path):
    head = BASE_SRC.replace("    function f(uint a) external {\n        a;", "    function f(uint a) external {\n        a + 1;")
    r = _only(_rank(tmp_path, BASE_SRC, head)[0])
    assert r.signature == "f(uint256)"


@needs_solc
def test_receive_counts_as_P0(tmp_path):
    head = BASE_SRC.replace("    event E(uint256 v);", "    event E(uint256 v);\n\n    receive() external payable {}")
    r = _only(_rank(tmp_path, BASE_SRC, head)[0])
    assert r.signature == "receive()" and r.priority == "P0"


@needs_solc
def test_net_new_file_functions_are_all_new(tmp_path):
    repo = make_repo(tmp_path)
    base = commit(repo, {"README.md": "x\n"})
    head = commit(repo, {"src/C.sol": BASE_SRC})
    fc = dl.classify_files(repo, base, head, ["src"])[0]
    ranked, reason = dl.rank_file(repo, base, head, fc)
    assert reason is None and ranked and all(r.change == "NEW" for r in ranked)
    assert {r.signature for r in ranked if r.priority == "P0"} >= {"guarded()", "pay(address,address)"}
    assert [r for r in ranked if r.signature == "setX()"][0].priority == "P1"   # internal: not an entry point


def test_unparseable_file_degrades(tmp_path):
    if dl.find_solc("pragma solidity ^0.8.0;") is None:
        pytest.skip("no svm solc installed")
    ranked, reason = _rank(tmp_path, BASE_SRC, BASE_SRC.replace("x = 1;", "x = = 1;"))
    assert ranked == [] and reason.startswith("parse failed")


def test_no_matching_solc_degrades(tmp_path):
    repo = make_repo(tmp_path)
    old = "pragma solidity 0.4.11;\ncontract C { function g() { } }\n"
    base = commit(repo, {"src/C.sol": old})
    head = commit(repo, {"src/C.sol": old.replace("{ }", "{ uint a; }")})
    fc = dl.classify_files(repo, base, head, ["src"])[0]
    ranked, reason = dl.rank_file(repo, base, head, fc, solc_finder=lambda src: dl.find_solc(src, tmp_path / "empty-svm"))
    assert ranked == [] and reason.startswith("no installed solc satisfies")


@needs_solc
def test_hunks_kept_verbatim(tmp_path):
    r = _only(_rank(tmp_path, BASE_SRC, BASE_SRC.replace("x = 1;", "x = 2;"))[0])
    assert any(h.startswith("@@ ") and "+        x = 2;" in h for h in r.hunks)


def test_find_solc_picks_highest_satisfying(tmp_path):
    for v in ("0.8.19", "0.8.28", "0.8.37", "0.7.6"):
        d = tmp_path / v
        d.mkdir()
        (d / f"solc-{v}").write_text("")
        (d / f"solc-{v}").chmod(0o755)
    assert dl.find_solc("pragma solidity ^0.8.20;", tmp_path).name == "solc-0.8.37"
    assert dl.find_solc("pragma solidity 0.8.28;", tmp_path).name == "solc-0.8.28"
    assert dl.find_solc("pragma solidity >=0.7.0 <0.8.0;", tmp_path).name == "solc-0.7.6"
    assert dl.find_solc("pragma solidity ^0.6.0;", tmp_path) is None


# ------------------------------------------------------------------ Task 3: manifest, deterministic output, CLI
def _two_commit_repo(tmp_path):
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/A.sol": contract("A", 4), "test/T.sol": contract("T", 1)})
    head = commit(repo, {"src/A.sol": contract("A", 4).replace("* 3;", "* 30;"), "src/B.sol": DISTINCT_SRC})
    return repo, base, head


DISTINCT_SRC = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

library Ticks {
    error OutOfRange(int24 tick);

    function clamp(int24 tick, int24 lo, int24 hi) internal pure returns (int24) {
        if (tick < lo || tick > hi) revert OutOfRange(tick);
        return tick;
    }
}
"""


@needs_solc
def test_copied_file_ranks_every_function_as_new(tmp_path):
    # A copy is never audited at its new path: matching the copy source must not hide its functions.
    repo = make_repo(tmp_path)
    base = commit(repo, {"src/C.sol": BASE_SRC})
    head = commit(repo, {"src/D.sol": BASE_SRC.replace("contract C", "contract D")})
    fcs = dl.classify_files(repo, base, head, ["src"])
    d = [c for c in fcs if c.path == "src/D.sol"][0]
    assert d.status == "COPIED" and d.old_path == "src/C.sol"
    ranked, reason = dl.rank_file(repo, base, head, d)
    assert reason is None and ranked and all(r.change == "NEW" for r in ranked)
    assert "pay(address,address)" in {r.signature for r in ranked if r.priority == "P0"}


def test_T06_unpinned_is_full_scope(tmp_path):
    repo, _, head = _two_commit_repo(tmp_path)
    m = dl.build_manifest(repo, "QF-T", None, None, head, ["src"])
    assert m["status"] == "FULL_SCOPE" and m["message"] == "Full scope (no pinned audit commit)"
    assert m["counts"] is None and m["base"] is None
    assert [f["status"] for f in m["files"]] == ["IN_SCOPE", "IN_SCOPE"]
    assert [f["path"] for f in m["files"]] == ["src/A.sol", "src/B.sol"]


def test_manifest_message_counts(tmp_path):
    repo, base, head = _two_commit_repo(tmp_path)
    m = dl.build_manifest(repo, "QF-T", base, "audits/r.pdf", head, ["src"])
    assert m["status"] == "DELTA" and m["message"].startswith("1 net-new, 1 modified in scope since ")
    assert m["message"].endswith(base[:8])
    assert m["counts"] == {"net_new": 1, "modified": 1, "deleted": 0, "renamed": 0, "copied": 0, "unresolved": 0}
    assert m["audit_report_ref"] == "audits/r.pdf" and m["head"] == head


def test_T10_repeat_run_byte_identical(tmp_path):
    repo, base, head = _two_commit_repo(tmp_path)
    outs = []
    for name in ("one", "two"):
        m = dl.build_manifest(repo, "QF-T", base, None, head, ["src"])
        outs.append(dl.write_manifest(m, tmp_path / name))
    (j1, md1), (j2, md2) = outs
    assert j1.name == "QF-T_DELTA.json" and md1.name == "QF-T_DELTA.md"
    assert j1.read_bytes() == j2.read_bytes() and md1.read_bytes() == md2.read_bytes()
    assert j1.read_text().endswith("\n")
    assert md1.read_text().rstrip().endswith("Fuzz targets are written by a human; this file only ranks where to look.")


def test_cli_error_exit_code(tmp_path, capsys):
    repo, base, head = _two_commit_repo(tmp_path)
    rc = dl.main(["--repo", str(repo), "--audit-id", "QF-T", "--pinned-ref", head, "--audited-commit", base,
                  "--out", str(tmp_path / "o")])
    assert rc == 2 and "missing scope_paths" in capsys.readouterr().err


def test_cli_writes_manifest(tmp_path):
    repo, base, head = _two_commit_repo(tmp_path)
    rc = dl.main(["--repo", str(repo), "--audit-id", "QF-T", "--pinned-ref", head, "--audited-commit", base,
                  "--scope", "src", "--out", str(tmp_path / "o")])
    assert rc == 0 and (tmp_path / "o" / "QF-T_DELTA.json").exists()
