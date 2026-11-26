"""The autopilot's safety properties: sandbox shape, ffi refusal, fact provenance, integrity refusal."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("qf_audit_autopilot", ROOT / "scripts" / "qf_audit_autopilot.py")
ap = importlib.util.module_from_spec(_spec)
sys.modules["qf_audit_autopilot"] = ap
_spec.loader.exec_module(ap)

WD = ROOT / "audit_targets" / "eigenlayer" / "foundry_audit"


def _argv():
    return ap.sandbox_argv(["forge", "test"], WD)


def test_sandbox_has_no_network_and_hides_home():
    a = _argv()
    assert "--unshare-all" in a                       # network, pid, ipc, uts, user namespaces
    i = a.index("--tmpfs", a.index("/tmp") + 1)       # the second tmpfs is $HOME
    assert a[i + 1] == str(Path.home())
    assert "--clearenv" in a


def test_sandbox_only_writable_bind_is_the_target_root():
    a = _argv()
    rw = [a[i + 1] for i, x in enumerate(a) if x == "--bind"]
    assert rw == [str((ROOT / "audit_targets" / "eigenlayer").resolve())]


@pytest.mark.parametrize("secret", [".config/qf", ".ssh", ".untether", ".local/libexec", ".gnupg", "mycelium/.env"])
def test_sandbox_never_mounts_secret_paths(secret):
    mounted = " ".join(_argv())
    assert str(Path.home() / secret) not in mounted


def test_sandbox_is_resource_bounded():
    a = " ".join(_argv())
    assert "MemoryMax=2G" in a and "CPUQuota=" in a and f"timeout {ap.HARNESS_TIMEOUT_S}" in a


def test_target_outside_audit_targets_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        ap.sandbox_argv(["true"], tmp_path)


def test_ffi_detection(tmp_path):
    (tmp_path / "foundry.toml").write_text("[profile.default]\nffi = true\n")
    assert ap.ffi_enabled(tmp_path)
    (tmp_path / "foundry.toml").write_text("[profile.default]\n# ffi = true\nffi = false\n")
    assert not ap.ffi_enabled(tmp_path)


@pytest.mark.parametrize("kv", ["scope_last_changed=2026-11-01", "max_bounty_usd=99", "us_eligible=yes", "terms_checked_on=soon"])
def test_humans_cannot_set_machine_facts_or_garbage(kv):
    with pytest.raises(ValueError):
        ap.parse_fact(kv)


def test_facts_overlay_registry_without_editing_it():
    eng = ap._load_module("qf_audit_goal_engine", "scripts/qf_audit_goal_engine.py")
    g = eng.COMPLIANT_GOAL_REGISTRY[-1]
    facts = {g.audit_id: {"us_eligible": {"value": True}, "scope_last_changed": {"value": "2026-11-01"},
                          "max_bounty_usd": {"value": 1}}}            # unknown keys are ignored
    m = ap.merge_facts(g, facts)
    assert m.us_eligible is True and m.scope_last_changed == "2026-11-01"
    assert m.max_bounty_usd == g.max_bounty_usd and g.us_eligible is None   # original untouched


def test_integrity_refuses_modified_or_uncommitted_engine(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "scripts").mkdir()
    for rel in ap.GUARDED_FILES:
        (tmp_path / rel).write_text("x = 1\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"], check=True)
    (tmp_path / ap.GUARDED_FILES[0]).write_text("x = 2  # loosened gate\n")
    problems = ap.integrity_problems(tmp_path)
    assert any("differs from the last commit" in p for p in problems)
    (tmp_path / ap.GUARDED_FILES[1]).unlink()
    subprocess.run(["git", "-C", str(tmp_path), "rm", "-q", "--cached", ap.GUARDED_FILES[1]], check=True)
    assert any("not committed" in p for p in ap.integrity_problems(tmp_path))


# ------------------------------------------------------------------ unaudited delta wiring
@pytest.mark.parametrize("kv,expected", [("audited_commit=" + "a" * 40, "a" * 40), ("audited_commit=null", None),
                                         ("audit_report_ref=audits/x.pdf", "audits/x.pdf"),
                                         ("audit_report_ref=null", None)])
def test_audit_baseline_facts_are_human_settable(kv, expected):
    assert ap.parse_fact(kv)[1] == expected


@pytest.mark.parametrize("kv", ["audited_commit=abc", "audited_commit=" + "g" * 40, "audit_report_ref="])
def test_bad_baseline_facts_rejected(kv):
    with pytest.raises(ValueError):
        ap.parse_fact(kv)


def test_delta_module_is_guarded_and_tested_by_preflight():
    assert "scripts/qf_audit_delta.py" in ap.GUARDED_FILES
    assert "tests/test_qf_audit_delta.py" in ap.ENGINE_TESTS


def test_baseline_facts_overlay_registry():
    eng = ap._load_module("qf_audit_goal_engine", "scripts/qf_audit_goal_engine.py")
    g = eng.COMPLIANT_GOAL_REGISTRY[-1]
    m = ap.merge_facts(g, {g.audit_id: {"audited_commit": {"value": "b" * 40}, "audit_report_ref": {"value": "r.pdf"}}})
    assert m.audited_commit == "b" * 40 and m.audit_report_ref == "r.pdf"


def test_proposals_include_delta_line():
    out = ap.build_proposals([], {}, [], None, [], deltas={"QF-AUDIT-010": "2 net-new, 1 modified in scope since 6476e9d9"})
    assert "- **QF-AUDIT-010** delta: 2 net-new, 1 modified in scope since 6476e9d9" in out


def test_qf010_scope_is_the_contest_folder():
    eng = ap._load_module("qf_audit_goal_engine", "scripts/qf_audit_goal_engine.py")
    g = {x.audit_id: x for x in eng.COMPLIANT_GOAL_REGISTRY}["QF-AUDIT-010"]
    assert g.scope_paths == ["src/adapters/midnight"]


def test_dropped_fact_suppresses_proposals():
    assert ap.parse_fact("dropped=true") == ("dropped", True)
    assert ap.parse_fact("dropped=false") == ("dropped", False)
    eng = ap._load_module("qf_audit_goal_engine", "scripts/qf_audit_goal_engine.py")
    dropped_goal = ap.merge_facts(eng.COMPLIANT_GOAL_REGISTRY[-1], {"QF-AUDIT-010": {"dropped": {"value": True}}})
    blocked = [{"audit_id": "QF-AUDIT-010", "name": "Midnight", "reason": "dropped by owner"}]
    out = ap.build_proposals([dropped_goal], {}, blocked, None, [], deltas={})
    assert not any("QF-AUDIT-010" in line for line in out)


def test_git_repo_for_resolves_sibling_clone_under_target_root():
    eng = ap._load_module("qf_audit_goal_engine", "scripts/qf_audit_goal_engine.py")
    by_id = {x.audit_id: x for x in eng.COMPLIANT_GOAL_REGISTRY}
    for aid, expected_dir in [
        ("QF-AUDIT-001", "base-nitro-validator"),
        ("QF-AUDIT-002", "hyperlane-monorepo"),
        ("QF-AUDIT-004", "aave-v3-core"),
        ("QF-AUDIT-006", "dss"),
        ("QF-AUDIT-008", "eigenlayer-contracts"),
    ]:
        repo = ap.git_repo_for(by_id[aid])
        if (ROOT / "audit_targets").exists() and repo is not None:
            assert repo.name == expected_dir

