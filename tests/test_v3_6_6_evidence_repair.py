"""v3.6.6: evidence-driven failure diagnosis and DUPLICATE_REPAIR detection.

1. diagnose_failure labelled every AssertionError on a component whose spec returns tuples as
   TYPE_MISMATCH_RETURN_CONTAINER, so the repair prompts for MerkleTree and IntervalSet told the model
   to check container types while the real defects were logic errors
   (logs/v3_6_6_repair_probe/FINDINGS.md). A container mismatch now needs evidence in the failure itself.
2. qwen2.5-coder:7b returned the draft it was asked to repair byte for byte; such a repair is
   now logged as DUPLICATE_REPAIR and excluded from the distinct-attempt count.
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from mcp_layer.providers.autonomous_failure_recovery import (
    AutonomousFailureRecoveryEngine,
    container_type_evidence,
    diagnose_failure,
)
from mcp_layer.providers.qa_test_architect import QATestArchitect
from scripts.benchmark_v3_4_three_run_certification import BENCHMARK_TASKS
from tests.test_v3_6_5_sampling_and_fallback import (  # noqa: F401  (tx_manager is a fixture)
    _dev_calls,
    _fail,
    _pipeline,
    _run_task,
    tx_manager,
)

# The real public-test failure the IntervalSet repair prompt carried in the 10:04 diagfix rerun.
INTERVALSET_VALUE_FAILURE = """
    def test_normal_operations():
        iset = IntervalSet()
        iset.add_interval(1.0, 3.0)
        assert iset.get_intervals() == [(1.0, 3.0)]
        assert iset.total_length() == 2.0
        iset.add_interval(2.0, 4.0)
>       assert iset.get_intervals() == [(1.0, 4.0)]
E       assert [] == [(1.0, 4.0)]
E
E         Right contains one more item: (1.0, 4.0)
E         Use -v to get more diff

tests/test_interval_set.py:19: AssertionError
FAILED tests/test_interval_set.py::test_normal_operations - assert [] == [(1....
"""

# The v3.6.3 hidden-test failure that really was a container mismatch.
INTERVALSET_DIFF_FAILURE = """
>       assert intervals[0] == (0.0, 3.0)
E       assert [0.0, 3.0] == (0.0, 3.0)
E
E         Full diff:
E         - (
E         + [
E               0.0,
E               3.0,
"""


def _contract(component: str):
    task = next(t for t in BENCHMARK_TASKS if t.component_name == component)
    module = task.target_file_rel.rsplit("/", 1)[-1][:-3]
    return task, QATestArchitect().extract_specification_contract(
        directive=task.directive, component_name=component, module_name=module)


# ── evidence detector ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("output", [
    "AssertionError: assert [[1.0, 5.0]] == [(1.0, 5.0)]",
    "E       assert [0.0, 3.0] == (0.0, 3.0)",
    "E       assert [('a', 'b')] != [['a', 'b']]",
    INTERVALSET_DIFF_FAILURE,
    "TypeError: unhashable type: 'list'",
    "TypeError: can only concatenate tuple (not \"list\") to tuple",
    "E       assert isinstance([1.0, 2.0], tuple)",
])
def test_real_container_evidence_is_detected(output):
    assert container_type_evidence(output) is True


@pytest.mark.parametrize("output", [
    INTERVALSET_VALUE_FAILURE,                       # wrong value: [] vs [(1.0, 4.0)]
    "E       assert [(1.0, 1.5)] == [(1.0, 1.5), (2.5, 4.0)]",   # missing element, same types
    "E       assert 'abc' == 'abd'",
    "    assert iset.get_intervals() == [(1.0, 3.0)]",  # test source line, not the failed comparison
    "the words list and tuple appear in a comment",     # the old rule fired on this
    "",
])
def test_value_failures_are_not_container_evidence(output):
    assert container_type_evidence(output) is False


# ── diagnose_failure ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("component", ["IntervalSet", "MerkleTree"])
def test_value_assertion_on_tuple_returning_spec_is_behavioral_not_container(component):
    """The v3.6.5 regression: a tuple-returning contract alone used to force the container label."""
    _task, contract = _contract(component)
    assert any("tuple" in (m.return_type or "").lower() for m in contract.methods)
    _cat, codes, steps, _summary = diagnose_failure(INTERVALSET_VALUE_FAILURE, contract=contract)
    assert "TYPE_MISMATCH_RETURN_CONTAINER" not in codes
    assert codes == ["BEHAVIORAL_DEFECT"]
    assert "wrong value, not a wrong type" in steps[0]


def test_container_evidence_still_yields_type_mismatch():
    _task, contract = _contract("IntervalSet")
    _cat, codes, _steps, _summary = diagnose_failure(INTERVALSET_DIFF_FAILURE, contract=contract)
    assert "TYPE_MISMATCH_RETURN_CONTAINER" in codes


def test_unrecognised_non_assertion_failure_is_unknown():
    _cat, codes, _steps, _summary = diagnose_failure("Segmentation fault (core dumped)")
    assert codes == ["UNKNOWN_FAILURE"]


def test_repair_prompt_no_longer_tells_the_model_to_check_container_types():
    task, contract = _contract("IntervalSet")
    rec = AutonomousFailureRecoveryEngine().build_recovery_directive(
        task_id="t", attempt=1, directive=task.directive, contract=contract,
        code_text="class IntervalSet: pass", failure_output=INTERVALSET_VALUE_FAILURE)
    assert rec.root_cause_codes == ["BEHAVIORAL_DEFECT"]
    assert "container types" not in rec.developer_repair_prompt
    assert "assert [] == [(1.0, 4.0)]" in rec.developer_repair_prompt  # the evidence still reaches the model


# ── DUPLICATE_REPAIR ─────────────────────────────────────────────────────────────
def test_identical_repair_is_logged_and_not_counted_as_distinct(tmp_path, tx_manager, monkeypatch, caplog):
    """The mock Developer returns the same draft every time, as qwen2.5-coder:7b did."""
    import logging
    monkeypatch.setenv("QF_OLLAMA_SEED", "500")
    calls: List[Dict[str, Any]] = []
    runs = [_fail("test_a"), _fail("test_b"), _fail("test_c"), _fail("test_d")]  # never "stuck"
    with caplog.at_level(logging.WARNING, logger="qflex.swe_pipeline"):
        report = _run_task(_pipeline(tmp_path, tx_manager, calls, runs), "exp-r1-bench-t06-x")

    assert report.rework_attempts == 3
    assert report.duplicate_repair_attempts == [1, 2, 3]
    assert report.distinct_rework_attempts == 0
    dups = [d for d in report.recovery_diagnostics if d.get("outcome") == "DUPLICATE_REPAIR"]
    assert [d["attempt"] for d in dups] == [1, 2, 3]
    assert sum("DUPLICATE_REPAIR" in r.getMessage() for r in caplog.records) == 3


def test_clean_slate_rewrite_is_not_flagged_as_duplicate_repair(tmp_path, tx_manager, monkeypatch):
    """DUPLICATE_REPAIR is about repair echoing its input; clean-slate is judged separately."""
    monkeypatch.setenv("QF_OLLAMA_SEED", "500")
    calls: List[Dict[str, Any]] = []
    stuck = _fail("test_get_proof", exc="IndexError")
    report = _run_task(_pipeline(tmp_path, tx_manager, calls, [stuck] * 4), "exp-r1-bench-t06-x")
    assert [c["agent_id"].split("::")[1] for c in _dev_calls(calls)] == [
        "qwen_dev", "code_repair_1", "clean_slate_2", "code_repair_3"]
    assert report.duplicate_repair_attempts == [1, 3]   # attempt 2 was the clean slate
    assert report.distinct_rework_attempts == 1


def test_duplicate_repair_draft_is_saved_under_its_own_kind(tmp_path, tx_manager, monkeypatch):
    import json
    monkeypatch.setenv("QF_OLLAMA_SEED", "500")
    monkeypatch.setenv("QF_SWE_DRAFT_DIR", str(tmp_path / "drafts"))
    calls: List[Dict[str, Any]] = []
    _run_task(_pipeline(tmp_path, tx_manager, calls, [_fail("test_a"), _fail("test_b"), _fail("test_c"),
                                                      _fail("test_d")]), "exp-r1-bench-t06-x")
    d = tmp_path / "drafts" / "exp-r1-bench-t06-x"
    kinds = [json.loads(l)["kind"] for l in (d / "attempts.jsonl").read_text().splitlines()
             if json.loads(l)["event"] == "draft"]
    assert kinds == ["initial", "repair_duplicate", "repair_duplicate", "repair_duplicate"]


def test_a_changed_repair_is_not_a_duplicate(tmp_path, tx_manager, monkeypatch):
    from mcp_layer.mesh_router import InferenceResult
    from unittest.mock import AsyncMock
    monkeypatch.setenv("QF_OLLAMA_SEED", "500")
    calls: List[Dict[str, Any]] = []
    pipe = _pipeline(tmp_path, tx_manager, calls, [_fail("test_a"), _fail("test_b"), _fail("test_c"),
                                                   _fail("test_d")])
    counter = {"n": 0}

    async def dispatch(**kw):
        calls.append(kw)
        aid = kw["agent_id"]
        if "planner" in aid:
            text = "Plan."
        elif "qwen_test" in aid:
            text = "def test_x():\n    assert True"
        else:
            counter["n"] += 1
            text = f"def token_bucket():\n    return {counter['n']}"   # a new draft every call
        return InferenceResult(status="OK", target_node="qfx-yoga", model="m", response_text=text,
                               latency_ms=1.0, tokens_evaluated=1, eval_duration_ms=1.0)

    pipe.router.dispatch_inference = AsyncMock(side_effect=dispatch)
    report = _run_task(pipe, "exp-r1-bench-t06-x")
    assert report.duplicate_repair_attempts == []
    assert report.distinct_rework_attempts == 3
