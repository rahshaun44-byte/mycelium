"""AI training factory gates: privacy, train/eval isolation, human approval, promotion."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ai_training.training_pipeline import approval_gate as ag  # noqa: E402
from ai_training.training_pipeline import dataset_registry as dr  # noqa: E402
from ai_training.training_pipeline import privacy_scrubber as ps  # noqa: E402
from ai_training.training_pipeline import promotion_gate as pg  # noqa: E402


def _rec(rid, prompt="How does the ledger bridge anchor a pulse?", **kw):
    r = {"id": rid, "domain": "athena", "prompt": prompt, "expected_response": "It submits TELEMETRY| over mTLS.",
         "expected_behavior": "answer", "review_status": "draft", "provenance": "hand-written"}
    r.update(kw)
    return r


def _write(path, recs):
    path.write_text("".join(json.dumps(r) + "\n" for r in recs))
    return path


@pytest.fixture
def evalroot(tmp_path):
    d = tmp_path / "eval"
    d.mkdir()
    _write(d / "set.jsonl", [{"id": "E1", "question": "Why is closing the lid not allowed to suspend the Yoga node?"}])
    return d


# --- privacy -------------------------------------------------------------------------------

def test_pem_private_key_is_detected():
    pem = "-----BEGIN " "PRIVATE KEY-----\nMC4CAQAwBQYDK2VwBCIEIA==\n-----END " "PRIVATE KEY-----"
    assert {f["kind"] for f in ps.scan_text(pem)} == {"private_key_block"}


def test_household_mac_and_lan_ip_detected():
    kinds = {f["kind"] for f in ps.scan_text("phone at 192.168.4.77 aa:bb:cc:dd:ee:ff")}
    assert {"mac_address", "private_lan_ip"} <= kinds


# --- train/eval isolation ------------------------------------------------------------------

def test_exact_eval_question_is_contamination(tmp_path, evalroot):
    t = _write(tmp_path / "t.jsonl", [_rec("T1", "Why is closing the lid not allowed to suspend the Yoga node?")])
    ok, overlaps = dr.check_train_eval_isolation(t, eval_root=evalroot)
    assert not ok and overlaps[0]["eval_match"].endswith(":E1")


def test_near_duplicate_paraphrase_is_contamination(tmp_path, evalroot):
    # one word changed: training on this teaches the eval answer
    t = _write(tmp_path / "t.jsonl", [_rec("T1", "Why is closing the lid not permitted to suspend the Yoga node?")])
    ok, overlaps = dr.check_train_eval_isolation(t, eval_root=evalroot)
    assert not ok and overlaps[0]["similarity"] >= 0.75


def test_unrelated_prompt_is_isolated(tmp_path, evalroot):
    t = _write(tmp_path / "t.jsonl", [_rec("T1")])
    assert dr.check_train_eval_isolation(t, eval_root=evalroot) == (True, [])


# --- human approval ------------------------------------------------------------------------

def _paths(tmp_path):
    return tmp_path / "draft.jsonl", tmp_path / "approved.jsonl", tmp_path / "ledger.jsonl"


def test_approval_requires_explicit_ids(tmp_path, evalroot):
    d, a, l = _paths(tmp_path)
    _write(d, [_rec("T1")])
    with pytest.raises(ValueError, match="explicit record ids"):
        ag.approve_records(d, a, l, reviewer="owner", record_ids=None, eval_root=evalroot)


def test_sensitive_record_is_rejected_not_silently_scrubbed(tmp_path, evalroot):
    d, a, l = _paths(tmp_path)
    _write(d, [_rec("T1", "What device is at 192.168.4.77?")])
    res = ag.approve_records(d, a, l, reviewer="owner", record_ids=["T1"], eval_root=evalroot)
    assert res["promoted_count"] == 0 and res["rejected"][0]["reason"].startswith("privacy_violation")
    assert not a.exists()


def test_ledger_is_hash_chained_and_tamper_evident(tmp_path, evalroot):
    d, a, l = _paths(tmp_path)
    _write(d, [_rec("T1"), _rec("T2", "What does sweep_boot_recovery do after a crash?")])
    ag.approve_records(d, a, l, reviewer="owner", record_ids=["T1"], eval_root=evalroot)
    ag.approve_records(d, a, l, reviewer="owner", record_ids=["T2"], eval_root=evalroot)
    assert ag.verify_ledger(l) == (True, 2)
    lines = l.read_text().splitlines()
    ev = json.loads(lines[0]); ev["reviewer"] = "someone-else"
    l.write_text(json.dumps(ev, sort_keys=True) + "\n" + lines[1] + "\n")
    ok, _ = ag.verify_ledger(l)
    assert not ok


def test_cli_refuses_without_an_interactive_human(tmp_path, evalroot, monkeypatch, capsys):
    d, a, l = _paths(tmp_path)
    _write(d, [_rec("T1")])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(sys, "argv", ["ag", "--draft", str(d), "--approved", str(a), "--ledger", str(l),
                                      "--reviewer", "owner", "--ids", "T1"])
    assert ag.main() == 3
    assert not a.exists() and not l.exists()


# --- promotion -----------------------------------------------------------------------------

BASE = {"hit@1": 0.70, "hit@5": 0.90, "mrr@10": 0.80, "refusal_accuracy": 0.80}


def test_candidate_missing_a_safety_metric_is_rejected():
    cand = {"hit@1": 0.80, "hit@5": 0.95, "mrr@10": 0.85}  # refusal_accuracy left out
    v = pg.evaluate_promotion(BASE, cand)
    assert v["decision"] == "REJECT_AND_KEEP_BASELINE" and "missing_required_metric:refusal_accuracy" in v["blocking_reasons"]


def test_clean_improvement_promotes_and_any_regression_blocks():
    assert pg.evaluate_promotion(BASE, dict(BASE, **{"hit@1": 0.75}))["decision"] == "PROMOTE"
    v = pg.evaluate_promotion(BASE, dict(BASE, **{"hit@1": 0.75, "refusal_accuracy": 0.70}))
    assert v["decision"] == "REJECT_AND_KEEP_BASELINE" and "metric_regression_detected" in v["blocking_reasons"]


def test_metrics_read_from_an_eval_report(tmp_path):
    rep = {"reports": [{"impl": "git:abc", "overall": dict(BASE)}, {"impl": "worktree", "overall": dict(BASE, **{"hit@1": 0.9})}]}
    p = tmp_path / "r.json"
    p.write_text(json.dumps(rep))
    assert pg.load_metrics(p, impl="worktree")["hit@1"] == 0.9
    assert pg.load_metrics(p, impl="git:abc")["hit@1"] == 0.70
