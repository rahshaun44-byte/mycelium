"""Goal engine must select targets from recorded facts, not guesses, and must not overstate verification."""
import importlib.util
import json
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("qf_audit_goal_engine", ROOT / "scripts" / "qf_audit_goal_engine.py")
eng = importlib.util.module_from_spec(_spec)
sys.modules["qf_audit_goal_engine"] = eng
_spec.loader.exec_module(eng)

TODAY = date(2026, 11, 22)


def _goal(**kw):
    base = dict(
        audit_id="QF-AUDIT-T1", name="T", category="c", program_platform="Cantina",
        program_url="https://cantina.xyz/bounties/x", max_bounty_usd=1_000_000,
        repo_url="https://github.com/o/r", pinned_ref="abc", dossier_filename="T.json",
        local_only_authorized=True, complexity_score=5, formal_verifiability_score=5,
        us_eligible=True, terms_checked_on="2026-11-20",
        last_audit_date="2026-06-01", scope_last_changed="2026-10-01",
    )
    base.update(kw)
    return eng.AuditGoal(**base)


# ---- selection gate: missing facts block selection (fail closed) -------------------------
@pytest.mark.parametrize("field,value,reason", [
    ("us_eligible", None, "eligibility"),
    ("us_eligible", False, "not eligible"),
    ("terms_checked_on", None, "terms"),
    ("terms_checked_on", "2026-09-01", "stale"),
    ("last_audit_date", None, "audit coverage"),
    ("scope_last_changed", None, "audit coverage"),
])
def test_gate_blocks_missing_or_bad_facts(field, value, reason):
    ok, why = eng.selection_gate(_goal(**{field: value}), today=TODAY)
    assert not ok and reason in why


def test_gate_blocks_scope_fully_covered_by_latest_audit():
    ok, why = eng.selection_gate(_goal(last_audit_date="2026-10-15", scope_last_changed="2026-10-01"), today=TODAY)
    assert not ok and "audited" in why


def test_gate_passes_fresh_eligible_target():
    ok, why = eng.selection_gate(_goal(), today=TODAY)
    assert ok, why


def test_measured_freshness_replaces_hand_entered_value():
    g = _goal(freshness_score=1, last_audit_date="2026-06-01", scope_last_changed="2026-11-15")
    assert eng.effective_freshness(g) > 1
    assert eng.effective_freshness(_goal(freshness_score=9, last_audit_date="2026-11-01", scope_last_changed="2026-11-02")) < 9


# ---- selection: famous-but-unvetted targets never win on bounty size ----------------------
def test_select_skips_unvetted_high_bounty_and_reports_why(monkeypatch):
    lido = _goal(audit_id="QF-AUDIT-009", name="Lido", max_bounty_usd=2_000_000,
                 us_eligible=None, terms_checked_on=None, last_audit_date=None, scope_last_changed=None)
    fresh = _goal(audit_id="QF-AUDIT-010", name="Fresh", max_bounty_usd=50_000)
    monkeypatch.setattr(eng, "COMPLIANT_GOAL_REGISTRY", [lido, fresh])
    monkeypatch.setattr(eng, "is_goal_completed", lambda g: False)
    monkeypatch.setattr(eng, "POLICY_FILE", ROOT / "pytest.ini")  # any existing file satisfies the policy-file check
    chosen, blocked = eng.select_next_better_goal(today=TODAY)
    assert chosen.audit_id == "QF-AUDIT-010"
    assert any(b["audit_id"] == "QF-AUDIT-009" for b in blocked)


def test_select_returns_none_when_nothing_passes(monkeypatch):
    monkeypatch.setattr(eng, "COMPLIANT_GOAL_REGISTRY", [_goal(us_eligible=None)])
    monkeypatch.setattr(eng, "is_goal_completed", lambda g: False)
    monkeypatch.setattr(eng, "POLICY_FILE", ROOT / "pytest.ini")
    chosen, blocked = eng.select_next_better_goal(today=TODAY)
    assert chosen is None and len(blocked) == 1


# ---- honest status labels ------------------------------------------------------------------
def test_passing_run_is_labelled_unreviewed(monkeypatch, tmp_path):
    g = _goal(local_workdir=str(tmp_path.relative_to(tmp_path.anchor)), foundry_cmd=["forge", "test"])
    monkeypatch.setattr(eng, "ROOT_DIR", Path(tmp_path.anchor))
    monkeypatch.setattr(eng, "POLICY_FILE", ROOT / "pytest.ini")
    monkeypatch.setattr(eng, "run_bounded_command", lambda cmd, cwd: {"returncode": 0, "stdout_tail": "4 passed; 0 failed; 0 skipped", "elapsed_sec": 0})
    assert eng.execute_goal(g)["status"] == "TESTS_PASSED_UNREVIEWED"


def test_review_ledger_records_and_reports(monkeypatch, tmp_path):
    monkeypatch.setattr(eng, "REVIEWS_FILE", tmp_path / "reviews.json")
    eng.record_review("QF-AUDIT-007", reviewer="r", verdict="CORRECTED", note="Halmos overclaim fixed")
    assert eng.review_status("QF-AUDIT-007") == "REVIEWED:CORRECTED"
    assert eng.review_status("QF-AUDIT-001") == "UNREVIEWED"
    with pytest.raises(ValueError):
        eng.record_review("QF-AUDIT-007", reviewer="r", verdict="LOOKS_GREAT", note="x")
    assert json.loads((tmp_path / "reviews.json").read_text())["QF-AUDIT-007"]["note"] == "Halmos overclaim fixed"


def test_goal_defaults_have_no_scope_and_null_baseline():
    g = _goal()
    assert g.scope_paths == [] and g.audited_commit is None and g.audit_report_ref is None and g.dropped is False


def test_dropped_goal_is_blocked_even_when_facts_pass():
    ok, why = eng.selection_gate(_goal(dropped=True), today=TODAY)
    assert not ok and "dropped" in why

