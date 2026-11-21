"""v3.6.5: role-split sampling, clean-slate rework, and no circuit-breaker self-fallback.

v3.6.4 (logs/v3_6_4_temperature_rerun/) showed two defects these tests pin:
1. One fixed seed with the Developer at 0.2 made every rework attempt and every run regenerate
   the same code (IntervalSet failed at interval_set.py:19 in all 9 rework attempts).
2. When the 7B Developer timed out on qfx-yoga, MeshRouter "fell back" to qfx-yoga itself.
"""
from __future__ import annotations

import asyncio
import itertools
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest

from mcp_layer.autonomous_swe_pipeline import (
    AutonomousSWEPipeline,
    DiagnosticReport,
    FailureClassification,
)
from mcp_layer.autonomous_verifier import AutonomousVerifier
from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.mesh_router import InferenceResult, MeshRouter, RoutingDecision
from mcp_layer.providers import sampling_policy as sp
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.providers.provider_registry import ProviderRegistry
from mcp_layer.shared_working_memory import SharedWorkingMemory


def run(coro):
    return asyncio.run(coro)


# ── sampling policy ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("attempt,expected", [(0, 0.2), (1, 0.4), (2, 0.6), (3, 0.6), (9, 0.6)])
def test_developer_temperature_escalates_then_holds(attempt, expected):
    assert sp.developer_temperature(attempt) == expected


def test_judges_are_deterministic():
    assert sp.JUDGE_TEMPERATURE == 0.0


def test_developer_seed_is_unique_per_run_and_attempt(monkeypatch):
    monkeypatch.setenv("QF_OLLAMA_SEED", "1337")
    grid = [(r, a) for r in (1, 2, 3) for a in range(4)]
    seeds = [sp.developer_seed(r, a) for r, a in grid]
    assert len(set(seeds)) == len(grid)
    assert sp.judge_seed() == 1337 and 1337 not in seeds  # benchmark runs start at 1


def test_developer_seed_follows_the_base_seed(monkeypatch):
    monkeypatch.setenv("QF_OLLAMA_SEED", "10")
    assert sp.developer_seed(2, 3) == 10 + 2 * sp.RUN_SEED_STRIDE + 3
    monkeypatch.delenv("QF_OLLAMA_SEED")
    assert sp.developer_seed(2, 3) == sp.DEFAULT_BASE_SEED + 2 * sp.RUN_SEED_STRIDE + 3


def test_invalid_base_seed_fails_loudly(monkeypatch):
    monkeypatch.setenv("QF_OLLAMA_SEED", "abc")
    with pytest.raises(ValueError, match="QF_OLLAMA_SEED"):
        sp.developer_seed(1, 0)


@pytest.mark.parametrize("task_id,expected", [
    ("exp_c_diverse_verifier-r2-bench-t06-interval-set", 2),
    ("exp_c_diverse_verifier-r13-bench-t04-ring-buffer", 13),
    ("task_swe_01", 0),
    ("", 0),
])
def test_run_index_from_task_id(task_id, expected):
    assert sp.run_index_from_task_id(task_id) == expected


_SUMMARY = (
    "..F.F\n"
    "FAILED tests/test_merkle_tree.py::test_contract_method_get_proof_2 - IndexErr...\n"
    "FAILED tests/test_merkle_tree.py::test_root - AssertionError: assert 'a' == 'b'\n"
)


def test_failure_signature_reads_pytest_short_summary():
    assert sp.failure_signature(_SUMMARY) == (
        ("tests/test_merkle_tree.py::test_contract_method_get_proof_2", "IndexErr"),
        ("tests/test_merkle_tree.py::test_root", "AssertionError"),
    )
    assert sp.failure_signature("FAILED tests/t.py::test_a\n") == (("tests/t.py::test_a", ""),)
    assert sp.failure_signature("1 passed") == ()


def test_repeated_failure_needs_identical_non_empty_signatures():
    sig = sp.failure_signature(_SUMMARY)
    assert sp.is_repeated_failure(sig, sig)
    assert not sp.is_repeated_failure(None, sig)
    assert not sp.is_repeated_failure(sig, sig[:1])          # one test fixed: progress, not stuck
    assert not sp.is_repeated_failure((), ())                 # unreadable output is never "stuck"


def test_describe_signature():
    sig = sp.failure_signature(_SUMMARY)
    assert sp.describe_signature(sig) == "test_contract_method_get_proof_2 (IndexErr), test_root (AssertionError)"
    many = tuple((f"t.py::test_{i}", "E") for i in range(5))
    assert sp.describe_signature(many) == "test_0 (E), test_1 (E), test_2 (E), +2 more"
    assert sp.describe_signature(()) == "unknown failure"


# ── seed plumbing: provider and registry ────────────────────────────────────────
def test_explicit_seed_overrides_the_fixed_env_seed(monkeypatch):
    monkeypatch.setenv("QF_OLLAMA_SEED", "1337")
    assert OllamaProvider.sampling_options(0.4, seed=7) == {"temperature": 0.4, "seed": 7}
    assert OllamaProvider.sampling_options(0.0) == {"temperature": 0.0, "seed": 1337}


class _SeedAware:
    def __init__(self):
        self.kw: Dict[str, Any] = {}

    async def generate(self, prompt, system="", temperature=0.2, *, model=None, max_tokens=4096,
                       timeout_sec=None, seed=None):
        self.kw = {"temperature": temperature, "seed": seed}
        return "ok"


class _SeedUnaware:
    def __init__(self):
        self.kw: Dict[str, Any] = {}

    async def generate(self, prompt, system="", temperature=0.2, *, model=None, max_tokens=4096,
                       timeout_sec=None):
        self.kw = {"temperature": temperature}
        return "ok"


def test_registry_passes_seed_only_to_providers_that_accept_it():
    aware, unaware = _SeedAware(), _SeedUnaware()
    for p in (aware, unaware):
        run(ProviderRegistry._invoke_provider(p, "p", "", 0.6, model=None, max_tokens=10,
                                              timeout_sec=None, agent_id=None, seed=2003))
    assert aware.kw == {"temperature": 0.6, "seed": 2003}
    assert unaware.kw == {"temperature": 0.6}  # no TypeError for cloud/placeholder providers


# ── pipeline: per-attempt sampling and clean-slate rework ──────────────────────────
@pytest.fixture
def tx_manager(tmp_path):
    tm = MagicMock(spec=WorktreeTransactionManager)
    wt = tmp_path / "wt"
    wt.mkdir()
    tm.create_worktree.return_value = {"status": "CREATED", "task_id": "t", "branch": "b", "worktree_path": str(wt)}
    tm.get_worktree_diff.return_value = "diff"
    tm.commit_worktree.return_value = {"status": "COMMITTED", "commit_hash": "abc"}
    tm.run_isolated_tests.return_value = {"status": "FAILED", "exit_code": 1, "stdout": "AssertionError", "stderr": ""}
    return tm


def _fail(*tests: str, exc: str = "AssertionError") -> Dict[str, Any]:
    """One failing pytest run whose short summary names `tests`."""
    summary = "\n".join(f"FAILED tests/test_limiter.py::{name} - {exc}: boom" for name in tests)
    return {"status": "FAILED", "exit_code": 1, "stdout": f"F\n{summary}\n", "stderr": ""}


def _pipeline(tmp_path, tx_manager, calls: List[Dict[str, Any]], test_runs: List[Dict[str, Any]]):
    """`test_runs[k]` is the public-test result after attempt k (0 = initial draft)."""
    async def dispatch(**kw):
        calls.append(kw)
        aid = kw["agent_id"]
        if "planner" in aid:
            text = "Plan: a token bucket with refill on read."
        elif "qwen_test" in aid:
            text = "def test_x():\n    assert True"
        else:
            text = "def token_bucket():\n    return 'STUCK_DRAFT'"
        return InferenceResult(status="OK", target_node="qfx-yoga", model=kw.get("requested_model") or "m",
                               response_text=text, latency_ms=1.0, tokens_evaluated=1, eval_duration_ms=1.0)

    router = MagicMock()
    router.dispatch_inference = AsyncMock(side_effect=dispatch)
    tx_manager.run_isolated_tests.side_effect = list(test_runs)
    pipe = AutonomousSWEPipeline(
        router=router,
        tx_manager=tx_manager,
        verifier=AutonomousVerifier(),
        memory=SharedWorkingMemory(ledger_path=tmp_path / "mem.jsonl"),
        audit_log=tmp_path / "audit.jsonl",
    )
    pipe.diagnose_test_failure = lambda **_kw: DiagnosticReport(
        classification=FailureClassification.IMPLEMENTATION_DEFECT, confidence=0.85,
        failing_file="src/limiter.py", failing_line=37, recommended_agent="qwen_dev",
        evidence="assert failed", traceback_snippet="E   AssertionError: boom",
    )
    return pipe


def _dev_calls(calls):
    return [c for c in calls if any(s in c["agent_id"] for s in ("::qwen_dev", "::code_repair_", "::clean_slate_"))]


def _run_task(pipe, task_id, max_rework=3):
    return run(pipe.execute_task(
        task_id=task_id, directive="Implement token bucket limiter",
        target_file_rel="src/limiter.py", test_file_rel="tests/test_limiter.py", max_rework_attempts=max_rework,
    ))


_CHANGING = [_fail("test_a"), _fail("test_b"), _fail("test_c"), _fail("test_d")]  # never the same twice


def test_developer_gets_a_new_seed_and_hotter_temperature_each_attempt(tmp_path, tx_manager, monkeypatch):
    monkeypatch.setenv("QF_OLLAMA_SEED", "500")
    calls: List[Dict[str, Any]] = []
    report = _run_task(_pipeline(tmp_path, tx_manager, calls, _CHANGING), "exp-r2-bench-t06-x")

    dev = _dev_calls(calls)
    assert [c["agent_id"].split("::")[1] for c in dev] == ["qwen_dev", "code_repair_1", "code_repair_2", "code_repair_3"]
    assert [c["options"]["temperature"] for c in dev] == [0.2, 0.4, 0.6, 0.6]
    assert [c["options"]["seed"] for c in dev] == [2500, 2501, 2502, 2503]
    assert report.rework_attempts == 3
    assert not [d for d in report.recovery_diagnostics if d.get("strategy") == "CLEAN_SLATE"]


def test_qa_generation_is_deterministic(tmp_path, tx_manager, monkeypatch):
    monkeypatch.setenv("QF_OLLAMA_SEED", "500")
    calls: List[Dict[str, Any]] = []
    _run_task(_pipeline(tmp_path, tx_manager, calls, _CHANGING), "exp-r2-bench-t06-x")
    qa = [c for c in calls if "::qwen_test" in c["agent_id"]]
    assert qa and all(c["options"] == {"temperature": 0.0, "seed": 500} for c in qa)


def test_same_tests_failing_the_same_way_twice_triggers_a_clean_slate_rewrite(tmp_path, tx_manager, monkeypatch):
    monkeypatch.setenv("QF_OLLAMA_SEED", "500")
    calls: List[Dict[str, Any]] = []
    stuck = _fail("test_get_proof", exc="IndexError")
    # initial draft and rework 1 fail identically -> rework 2 is a clean slate; rework 3 patches it
    pipe = _pipeline(tmp_path, tx_manager, calls, [stuck, stuck, stuck, stuck])
    report = _run_task(pipe, "exp-r1-bench-t06-x")

    dev = _dev_calls(calls)
    assert [c["agent_id"].split("::")[1] for c in dev] == ["qwen_dev", "code_repair_1", "clean_slate_2", "code_repair_3"]
    clean = dev[2]
    assert clean["options"] == {"temperature": 0.6, "seed": 1502}
    assert "CLEAN-SLATE REWRITE" in clean["prompt"]
    assert "test_get_proof (IndexError)" in clean["prompt"]  # names the real failure, not a line number
    assert "STUCK_DRAFT" not in clean["prompt"]          # the stuck draft is dropped, not patched
    assert "STUCK_DRAFT" in dev[1]["prompt"]             # ordinary repair still sees the draft
    assert [d for d in report.recovery_diagnostics if d.get("strategy") == "CLEAN_SLATE"] == [{
        "attempt": 2, "strategy": "CLEAN_SLATE",
        "repeated_failure": "test_get_proof (IndexError)", "last_raise_location": "src/limiter.py:37",
    }]


def test_partial_progress_is_not_treated_as_stuck(tmp_path, tx_manager, monkeypatch):
    """Two tests failing, then one: the repair is working, so keep patching."""
    monkeypatch.setenv("QF_OLLAMA_SEED", "500")
    calls: List[Dict[str, Any]] = []
    runs = [_fail("test_a", "test_b"), _fail("test_a"), _fail("test_b"), _fail("test_c")]
    _run_task(_pipeline(tmp_path, tx_manager, calls, runs), "exp-r1-bench-t06-x")
    assert not [c for c in _dev_calls(calls) if "::clean_slate_" in c["agent_id"]]


def test_clean_slate_resets_the_comparison(tmp_path, tx_manager, monkeypatch):
    """The fresh draft must fail the same way twice before it is thrown away again."""
    monkeypatch.setenv("QF_OLLAMA_SEED", "500")
    calls: List[Dict[str, Any]] = []
    stuck = _fail("test_get_proof", exc="IndexError")
    _run_task(_pipeline(tmp_path, tx_manager, calls, [stuck] * 6), "exp-r1-bench-t06-x", max_rework=5)
    kinds = [c["agent_id"].split("::")[1].rstrip("0123456789").rstrip("_") for c in _dev_calls(calls)]
    assert kinds == ["qwen_dev", "code_repair", "clean_slate", "code_repair", "clean_slate", "code_repair"]


# ── diagnoser: the implementation line is the implementation's, not the test's ──────
_MERKLE_TRACEBACK = """F
=================================== FAILURES ===================================
_______________________ test_contract_method_get_proof_2 _______________________
    def test_contract_method_get_proof_2():
        t = MerkleTree(["a", "b", "c"])
>       proof = t.get_proof(2)

tests/test_merkle_tree.py:21: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _
src/merkle_tree.py:30: in get_proof
    return self._walk(index)
src/merkle_tree.py:37: in _walk
    sibling_hash = self.nodes[sibling_index - 1]
E   IndexError: list index out of range
=========================== short test summary info ============================
FAILED tests/test_merkle_tree.py::test_contract_method_get_proof_2 - IndexErr...
1 failed, 4 passed in 0.03s
"""


def test_diagnosis_reports_the_deepest_implementation_frame(tmp_path, tx_manager):
    pipe = AutonomousSWEPipeline(router=MagicMock(), tx_manager=tx_manager, verifier=AutonomousVerifier(),
                                 memory=SharedWorkingMemory(ledger_path=tmp_path / "m.jsonl"),
                                 audit_log=tmp_path / "a.jsonl")
    diag = pipe.diagnose_test_failure(
        test_run={"status": "FAILED", "exit_code": 1, "stdout": _MERKLE_TRACEBACK, "stderr": ""},
        target_file_rel="src/merkle_tree.py", test_file_rel="tests/test_merkle_tree.py",
    )
    assert diag.classification is FailureClassification.IMPLEMENTATION_DEFECT
    assert (diag.failing_file, diag.failing_line) == ("src/merkle_tree.py", 37)  # not the test's :21


# ── mesh router: no self-fallback ──────────────────────────────────────────────────
def test_pinned_ladder_has_no_fallback_after_its_only_node_fails():
    r = MeshRouter.__new__(MeshRouter)
    assert r.fallback_candidates(WorkloadPriority.AGENT_EXECUTION, "qfx-yoga") == []
    assert r.fallback_candidates(WorkloadPriority.INTERACTIVE_IDE, "g6pro") == ["qfx-yoga"]
    assert r.fallback_candidates(WorkloadPriority.ATHENA_RAG, "qfx-yoga") == ["g6pro"]
    for prio in WorkloadPriority:
        for node in ("qfx-yoga", "g6pro"):
            assert node not in r.fallback_candidates(prio, node)


def _snapshot(models_by_node: Dict[str, List[str]]):
    nodes = {n: SimpleNamespace(installed_models=[SimpleNamespace(name=m) for m in ms], tailscale_ip=None)
             for n, ms in models_by_node.items()}
    return SimpleNamespace(nodes=nodes)


def _router(target_node, model, dispatch_async, snapshot=None):
    r = MeshRouter.__new__(MeshRouter)
    r.timeout_sec = 30.0
    r.dispatcher = SimpleNamespace(dispatch_async=dispatch_async)
    r.decisions: List[Dict[str, Any]] = []
    r.audit_ledger = SimpleNamespace(record_decision=lambda **kw: r.decisions.append(kw))
    reg = SimpleNamespace(mark_service_degraded=lambda *_a, **_kw: None)
    if snapshot is not None:
        reg.get_cached_snapshot_sync = lambda: snapshot
    r.registry = reg
    ep = "http://127.0.0.1:11434" if target_node == "qfx-yoga" else "http://100.110.134.92:11434"
    r.select_route = lambda priority, m: RoutingDecision(
        target_node=target_node, target_endpoint=ep, model=model, priority=priority)
    r._is_candidate_viable = lambda node, svc="ollama": (
        True, "http://127.0.0.1:11434" if node == "qfx-yoga" else "http://100.110.134.92:11434", None)
    return r


def test_yoga_timeout_on_7b_fails_cleanly_without_retrying_yoga(monkeypatch):
    import mcp_layer.mesh_router as mr
    monkeypatch.setattr(mr, "assert_authorized_node", lambda _e: None)
    endpoints: List[str] = []

    async def dispatch_async(**kw):
        endpoints.append(kw["arguments"]["endpoint"])
        raise TimeoutError("MCP tool 'mesh.ollama.generate' timed out after 180.0s")

    r = _router("qfx-yoga", "qwen2.5-coder:7b", dispatch_async)
    with pytest.raises(TimeoutError):
        run(r.dispatch_inference(agent_id="dev", prompt="p", priority=WorkloadPriority.AGENT_EXECUTION,
                                 requested_model="qwen2.5-coder:7b"))
    assert endpoints == ["http://127.0.0.1:11434"]          # one attempt, no self-fallback
    assert r.decisions[-1]["decision"] == "REJECTED"


def test_g6pro_failure_falls_back_to_a_different_node(monkeypatch):
    import mcp_layer.mesh_router as mr
    monkeypatch.setattr(mr, "assert_authorized_node", lambda _e: None)
    endpoints: List[str] = []

    async def dispatch_async(**kw):
        endpoints.append(kw["arguments"]["endpoint"])
        if "100.110.134.92" in kw["arguments"]["endpoint"]:
            raise TimeoutError("g6pro timed out")
        return {"data": {"response": "ok", "eval_count": 1}}

    snap = _snapshot({"g6pro": ["qwen2.5-coder:1.5b"], "qfx-yoga": ["qwen2.5-coder:1.5b", "qwen2.5-coder:7b"]})
    r = _router("g6pro", "qwen2.5-coder:1.5b", dispatch_async, snapshot=snap)
    res = run(r.dispatch_inference(agent_id="aud", prompt="p", priority=WorkloadPriority.INTERACTIVE_IDE,
                                   requested_model="qwen2.5-coder:1.5b"))
    assert res.status == "FALLBACK_OK" and res.target_node == "qfx-yoga"
    assert endpoints == ["http://100.110.134.92:11434", "http://127.0.0.1:11434"]


def test_fallback_skips_a_node_that_lacks_the_exact_model(monkeypatch):
    import mcp_layer.mesh_router as mr
    monkeypatch.setattr(mr, "assert_authorized_node", lambda _e: None)
    endpoints: List[str] = []

    async def dispatch_async(**kw):
        endpoints.append(kw["arguments"]["endpoint"])
        raise TimeoutError("yoga timed out")

    # g6pro has qwen2.5-coder:1.5b only; a base-name match would wrongly send it the 7B
    snap = _snapshot({"g6pro": ["qwen2.5-coder:1.5b"], "qfx-yoga": ["qwen2.5-coder:7b"]})
    r = _router("qfx-yoga", "qwen2.5-coder:7b", dispatch_async, snapshot=snap)
    with pytest.raises(TimeoutError):
        run(r.dispatch_inference(agent_id="rag", prompt="p", priority=WorkloadPriority.ATHENA_RAG,
                                 requested_model="qwen2.5-coder:7b"))
    assert endpoints == ["http://127.0.0.1:11434"]


@pytest.mark.parametrize("node,model,expected", [
    ("g6pro", "qwen2.5-coder:1.5b", True),
    ("g6pro", "qwen2.5-coder:7b", False),
    ("g6pro", "nomic-embed-text", True),        # untagged means :latest
    ("pavilion", "qwen2.5-coder:7b", None),     # unknown node: no inventory
])
def test_node_has_model_uses_exact_tags(node, model, expected):
    r = _router("qfx-yoga", model, None, snapshot=_snapshot({"g6pro": ["qwen2.5-coder:1.5b", "nomic-embed-text:latest"]}))
    assert r._node_has_model(node, model) is expected


def test_node_has_model_is_unknown_without_a_registry_snapshot():
    r = _router("qfx-yoga", "m", None)
    assert r._node_has_model("g6pro", "m") is None


# ── draft recorder and per-call sampling log ──────────────────────────────────────
def test_draft_recorder_saves_every_attempt_and_test_result(tmp_path, tx_manager, monkeypatch):
    import json as _json
    monkeypatch.setenv("QF_OLLAMA_SEED", "500")
    monkeypatch.setenv("QF_SWE_DRAFT_DIR", str(tmp_path / "drafts"))
    stuck = _fail("test_get_proof", exc="IndexError")
    calls: List[Dict[str, Any]] = []
    _run_task(_pipeline(tmp_path, tx_manager, calls, [stuck] * 4), "exp-r1-bench-t06-x")

    d = tmp_path / "drafts" / "exp-r1-bench-t06-x"
    assert sorted(p.name for p in d.glob("attempt_*.py")) == [
        # v3.6.6: the mock Developer echoes its input, so both repairs are DUPLICATE_REPAIRs
        "attempt_0_initial.py", "attempt_1_repair_duplicate.py", "attempt_2_clean_slate.py",
        "attempt_3_repair_duplicate.py"]
    assert (d / "attempt_0_initial.py").read_text() == "def token_bucket():\n    return 'STUCK_DRAFT'"
    events = [_json.loads(l) for l in (d / "attempts.jsonl").read_text().splitlines()]
    drafts = [e for e in events if e["event"] == "draft"]
    assert [(e["attempt"], e["kind"], e["sampling_options"]["temperature"], e["sampling_options"]["seed"])
            for e in drafts] == [(0, "initial", 0.2, 1500), (1, "repair_duplicate", 0.4, 1501),
                                 (2, "clean_slate", 0.6, 1502), (3, "repair_duplicate", 0.6, 1503)]
    tests = [e for e in events if e["event"] == "public_tests"]
    assert [e["attempt"] for e in tests] == [0, 1, 2, 3]
    assert tests[0]["failure_signature"] == [["tests/test_limiter.py::test_get_proof", "IndexError"]]
    assert len(list(d.glob("public_tests_at_attempt_*.py"))) == 1  # unchanged suite saved once


def test_draft_recorder_is_off_by_default(tmp_path, tx_manager, monkeypatch):
    monkeypatch.delenv("QF_SWE_DRAFT_DIR", raising=False)
    calls: List[Dict[str, Any]] = []
    _run_task(_pipeline(tmp_path, tx_manager, calls, _CHANGING), "exp-r1-bench-t06-x")
    assert not list(tmp_path.rglob("attempts.jsonl"))


class _OneShotRouter:
    registry = None

    async def dispatch_inference(self, **kw):
        return SimpleNamespace(response_text="ok", model=kw["requested_model"], target_node="g6pro",
                               tokens_evaluated=3, status="OK", details={})


def test_every_ollama_call_logs_its_sampling_options(caplog, monkeypatch):
    import logging
    monkeypatch.setenv("QF_OLLAMA_SEED", "42")
    with caplog.at_level(logging.INFO, logger="qflex.providers.ollama"):
        run(OllamaProvider(router=_OneShotRouter()).generate("p", temperature=0.0, agent_id="t::oracle_auditor",
                                                              model="qwen2.5-coder:1.5b"))
    line = next(r.getMessage() for r in caplog.records if "[PROVIDER:ollama] call" in r.getMessage())
    assert "agent=t::oracle_auditor" in line and "node=g6pro" in line
    assert 'options={"seed": 42, "temperature": 0.0}' in line
