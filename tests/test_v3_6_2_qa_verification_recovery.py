# tests/test_v3_6_2_qa_verification_recovery.py
"""
QuantumFlex v3.6.2 Verification Suite:
Tests for:
1. QATestArchitect (blind specification-driven contract extraction, multi-category
   coverage gating, rejection of v3.4 trivial/single-test suites, non-collapsing
   oracle repair, and blind QA-before-Developer ordering).
2. IndependentVerificationAgent (weight-diversity detection, strict non-override
   of failed deterministic/AST/coverage/public/hidden checks by LLM verifier, and
   PHI redaction).
3. AutonomousFailureRecoveryEngine (root-cause diagnosis across LRU ordering,
   list-vs-tuple return type, missing typing.Any, BloomFilter sizing/exceptions,
   hidden-test source isolation, complete public+hidden revalidation, and immutable
   initial failure accountability).
4. v3.6.2 Benchmark Harness & Release Gate extensions (`v36_pipeline_factory`,
   public + hidden >= 80% aggregate & per-run floor, 95% stretch tracking, and QA
   coverage / oracle abort telemetry).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import pytest

from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline
from mcp_layer.autonomous_verifier import AutonomousVerifier
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.mesh_router import InferenceResult
from mcp_layer.providers import (
    AutonomousFailureRecoveryEngine,
    FailureCategory,
    IndependentVerificationAgent,
    OllamaProvider,
    OracleAuditor,
    ProviderConfigError,
    ProviderRegistry,
    ProviderRole,
    QATestArchitect,
    evaluate_test_coverage,
    extract_specification_contract,
    load_role_configs,
)
from mcp_layer.reference_oracle import ReferenceOracle
from mcp_layer.security.data_classification_guard import (
    DataClassification,
    DataClassificationGuard,
    PHIAuditLedger,
)
from mcp_layer.shared_working_memory import SharedWorkingMemory
from scripts.benchmark_v3_4_three_run_certification import (
    BENCHMARK_TASKS,
    REF_IMPL_DIR,
    verify_suite_integrity,
)
from scripts.benchmark_v3_5_hybrid_evaluation import (
    ConfigMetricsSummary,
    EvaluationConfigSpec,
    TaskEvaluationRecord,
)
from scripts.benchmark_v3_6_sovereign_evaluation import (
    compute_extended_config_metrics,
    evaluate_v3_6_certification_gates,
    run_v36_sovereign_evaluation,
    v36_pipeline_factory,
)
from mcp_layer.providers.model_diversity_analyzer import analyze_role_model_diversity


def _run(coro):
    return asyncio.run(coro)


class FakeMeshRouter:
    def __init__(self, fn, node_override: str = "qfx-yoga") -> None:
        self.fn = fn
        self.node_override = node_override
        self.calls: List[Dict[str, Any]] = []

        class _Reg:
            async def refresh_once(self_inner):
                return None

        self.registry = _Reg()

    async def dispatch_inference(
        self,
        agent_id: str,
        prompt: str,
        priority,
        requested_model: str = "",
        system_prompt: str = "",
        timeout_sec: float = 30.0,
        options: Optional[Dict[str, Any]] = None,
    ) -> InferenceResult:
        self.calls.append(
            {
                "agent_id": agent_id,
                "model": requested_model,
                "prompt": prompt,
                "priority": priority,
            }
        )
        txt = self.fn(agent_id, requested_model, prompt)
        return InferenceResult(
            status="OK",
            target_node=self.node_override,
            model=requested_model or "mock-local",
            response_text=txt,
            latency_ms=4.0,
            tokens_evaluated=40,
            eval_duration_ms=2.0,
        )


def _init_temp_git_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@qf.local"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "QF Test"], cwd=repo, check=True, capture_output=True)
    (repo / "src").mkdir(exist_ok=True)
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "README.md").write_text("# v3.6.2 test repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    return repo


def _copy_ref_dir(tmp_path: Path) -> Path:
    dst = tmp_path / "ref_impls"
    dst.mkdir(parents=True, exist_ok=True)
    for src in REF_IMPL_DIR.glob("*.py"):
        (dst / src.name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    return dst


VALID_LRU_CODE = '''
from collections import OrderedDict
from typing import Any

class LRUCache:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self._store: OrderedDict[Any, Any] = OrderedDict()

    def get(self, key: Any) -> Any:
        if key not in self._store:
            return None
        self._store.move_to_end(key)
        return self._store[key]

    def put(self, key: Any, value: Any) -> None:
        if self.capacity <= 0:
            return
        if key in self._store:
            self._store.move_to_end(key)
            self._store[key] = value
            return
        if len(self._store) >= self.capacity:
            self._store.popitem(last=False)
        self._store[key] = value

    def size(self) -> int:
        return len(self._store)

    def clear(self) -> None:
        self._store.clear()
'''

VALID_LRU_COMPLETE_TEST = '''
def test_lru_init_positive_and_zero_boundary():
    c = LRUCache(2)
    assert c.size() == 0
    zero = LRUCache(0)
    zero.put("x", 1)
    assert zero.size() == 0
    assert zero.get("x") is None

def test_lru_put_get_and_eviction_order():
    c = LRUCache(2)
    c.put("a", 1)
    c.put("b", 2)
    assert c.get("a") == 1
    c.put("c", 3)
    assert c.get("b") is None
    assert c.get("a") == 1
    assert c.get("c") == 3

def test_lru_clear_and_missing():
    c = LRUCache(2)
    c.put("k", 99)
    assert c.size() == 1
    c.clear()
    assert c.size() == 0
    assert c.get("k") is None
'''

TRIVIAL_NEGATIVE_ONLY_LRU_TEST = '''
def test_lru_negative_and_zero_only():
    neg = LRUCache(-1)
    neg.put("a", 1)
    assert neg.get("a") is None
    zero = LRUCache(0)
    zero.put("b", 2)
    assert zero.get("b") is None
'''

PARTIAL_COLLAPSED_LRU_TEST = '''
def test_lru_put_only():
    c = LRUCache(2)
    c.put("a", 1)
    assert c.get("a") == 1
'''


# ── 1. Component 1: QATestArchitect Tests ────────────────────────────────────

def test_qa_architect_extracts_all_benchmark_contracts_and_rejects_v34_failures():
    qa = QATestArchitect()
    # Validate all 10 benchmark contracts extract deterministically without empty methods
    expected_methods = {
        "LRUCache": ["get", "put", "size", "clear"],
        "TokenBucketRateLimiter": ["acquire", "get_available_tokens", "reset"],
        "PrefixTrie": ["insert", "search", "starts_with", "delete", "get_words_with_prefix"],
        "RingBuffer": ["push", "pop", "peek", "is_empty", "is_full", "size"],
        "MerkleTree": ["add_leaf", "get_root_hash", "get_proof", "verify_proof"],
        "IntervalSet": ["add_interval", "remove_interval", "contains", "get_intervals", "total_length"],
        "DAGResolver": ["add_dependency", "resolve_order", "get_upstream_dependencies", "get_downstream_dependents"],
        "BloomFilter": ["add", "contains", "clear"],
        "StateMachine": ["add_state", "add_transition", "can_trigger", "trigger", "get_current_state"],
        "PriorityWorkloadQueue": ["enqueue", "dequeue", "peek", "age_tasks", "is_empty", "size"],
    }
    for task in BENCHMARK_TASKS:
        contract = qa.extract_specification_contract(
            task.directive, task.component_name, Path(task.target_file_rel).stem
        )
        assert contract.component_name == task.component_name
        assert contract.method_names() == expected_methods[task.component_name]

    # Reject historical v3.4 failure 1: LRUCache negative/zero capacity ONLY (r2-bench-t01)
    lru_task = BENCHMARK_TASKS[0]
    lru_contract = qa.extract_specification_contract(lru_task.directive, "LRUCache", "lru_cache")
    neg_cov = qa.evaluate_test_coverage(TRIVIAL_NEGATIVE_ONLY_LRU_TEST, lru_contract)
    assert neg_cov.passed is False
    assert neg_cov.has_positive_initialization is False
    assert "size" in neg_cov.missing_methods
    assert "clear" in neg_cov.missing_methods

    # Reject single-test missing methods on IntervalSet (r1-bench-t06)
    iset_task = next(t for t in BENCHMARK_TASKS if t.component_name == "IntervalSet")
    iset_contract = qa.extract_specification_contract(iset_task.directive, "IntervalSet", "interval_set")
    weak_iset = '''
def test_add_only():
    s = IntervalSet()
    s.add_interval(1.0, 3.0)
    assert s.total_length() == 2.0
'''
    iset_cov = qa.evaluate_test_coverage(weak_iset, iset_contract)
    assert iset_cov.passed is False
    assert set(["remove_interval", "contains", "get_intervals"]).issubset(set(iset_cov.missing_methods))

    # Accept complete multi-category LRUCache suite
    ok_cov = qa.evaluate_test_coverage(VALID_LRU_COMPLETE_TEST, lru_contract)
    assert ok_cov.passed is True
    assert ok_cov.has_positive_initialization is True
    assert ok_cov.missing_methods == []
    assert ok_cov.missing_categories == []
    assert ok_cov.coverage_score >= 0.85


def test_qa_architect_runs_blindly_before_developer_and_prevents_collapsed_repair(tmp_path):
    repo = _init_temp_git_repo(tmp_path)
    ref_dir = _copy_ref_dir(tmp_path)
    call_sequence: List[str] = []
    qa_prompts_seen: List[str] = []

    BAD_LRU_EXPECT = VALID_LRU_COMPLETE_TEST.replace("assert c.get(\"b\") is None", "assert c.get(\"b\") == 999")
    qa_attempt = {"n": 0}

    def responder(agent_id: str, _model: str, prompt: str) -> str:
        call_sequence.append(agent_id)
        if "athena_planner" in agent_id:
            return "- Design OrderedDict-backed LRUCache with positive/zero handling."
        if "oracle_auditor" in agent_id:
            if "Reference Execution Outcome: PASSED" in prompt:
                return json.dumps({"verdict": "VALID", "summary": "Matches ref."})
            return json.dumps({"verdict": "INVALID_TEST", "summary": "Expected 999 contradicts None."})
        if "qwen_test" in agent_id or "oracle_repair" in agent_id or "ast_guard_repair" in agent_id:
            qa_prompts_seen.append(prompt)
            qa_attempt["n"] += 1
            if qa_attempt["n"] == 1:
                return f"```python\n{BAD_LRU_EXPECT}\n```"
            if qa_attempt["n"] == 2:
                # Attempted collapse to 1 shallow test dropping size/clear!
                return f"```python\n{PARTIAL_COLLAPSED_LRU_TEST}\n```"
            return f"```python\n{VALID_LRU_COMPLETE_TEST}\n```"
        # Developer injects unique sentinel comment that QA MUST NEVER see
        return f"```python\n# DEVELOPER_PRIVATE_DRAFT_SENTINEL\n{VALID_LRU_CODE}\n```"

    router = FakeMeshRouter(responder)
    registry = ProviderRegistry(providers={"ollama": OllamaProvider(router=router)})
    pipe = AutonomousSWEPipeline(
        router=router,
        tx_manager=WorktreeTransactionManager(workspace_root=repo),
        verifier=AutonomousVerifier(),
        memory=SharedWorkingMemory(ledger_path=tmp_path / "mem.jsonl"),
        reference_oracle_inst=ReferenceOracle(reference_dir=ref_dir),
        provider_registry=registry,
        audit_log=tmp_path / "audit.jsonl",
        workspace_root=repo,
        enforce_qa_coverage_gate=True,
        qa_before_developer=True,
    )

    report = _run(
        pipe.execute_task(
            task_id="v362-blind-qa",
            directive=BENCHMARK_TASKS[0].directive,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )

    assert report.fully_certified is True
    assert report.qa_before_developer is True
    assert report.qa_coverage is not None and report.qa_coverage["passed"] is True
    contract = report.to_verification_contract()
    assert contract["qa_before_developer"] is True
    assert contract["qa_coverage_passed"] is True

    # QA ran BEFORE Developer, NEVER saw Developer sentinel, and rejected collapsed repair (qa_attempt == 3)
    qa_idx = next(i for i, aid in enumerate(call_sequence) if "qwen_test" in aid)
    dev_idx = next(i for i, aid in enumerate(call_sequence) if "qwen_dev" in aid)
    assert qa_idx < dev_idx
    assert all("DEVELOPER_PRIVATE_DRAFT_SENTINEL" not in p for p in qa_prompts_seen)
    assert qa_attempt["n"] == 3


def test_qa_coverage_gate_aborts_incomplete_suite_before_developer(tmp_path):
    repo = _init_temp_git_repo(tmp_path)
    ref_dir = _copy_ref_dir(tmp_path)
    dev_invocations = {"count": 0}

    def responder(agent_id: str, _model: str, _prompt: str) -> str:
        if "athena_planner" in agent_id:
            return "- Plan"
        if "qwen_test" in agent_id or "ast_guard_repair" in agent_id:
            return f"```python\n{TRIVIAL_NEGATIVE_ONLY_LRU_TEST}\n```"
        if "qwen_dev" in agent_id:
            dev_invocations["count"] += 1
        return f"```python\n{VALID_LRU_CODE}\n```"

    router = FakeMeshRouter(responder)
    registry = ProviderRegistry(providers={"ollama": OllamaProvider(router=router)})
    pipe = AutonomousSWEPipeline(
        router=router,
        tx_manager=WorktreeTransactionManager(workspace_root=repo),
        verifier=AutonomousVerifier(),
        memory=SharedWorkingMemory(ledger_path=tmp_path / "mem.jsonl"),
        reference_oracle_inst=ReferenceOracle(reference_dir=ref_dir),
        provider_registry=registry,
        audit_log=tmp_path / "audit.jsonl",
        workspace_root=repo,
        enforce_qa_coverage_gate=True,
        qa_before_developer=True,
    )

    report = _run(
        pipe.execute_task(
            task_id="v362-cov-abort",
            directive=BENCHMARK_TASKS[0].directive,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
        )
    )

    assert report.fully_certified is False
    assert report.commit_hash is None
    assert "Coverage Gate" in report.verification_verdict.summary
    assert dev_invocations["count"] == 0
    assert report.qa_coverage is not None and report.qa_coverage["passed"] is False


# ── 2. Component 2: IndependentVerificationAgent Tests ──────────────────────

def test_independent_verifier_never_overrides_failed_deterministic_gates_and_checks_diversity():
    homogeneous_inv = {
        "qwen2.5-coder:7b": {"digest": "d-q7", "parent_model": "", "family": "qwen2", "parameter_size": "7.6B", "embedding_length": 3584},
        "amara:latest": {"digest": "d-am", "parent_model": "qwen2.5-coder:7b", "family": "qwen2", "parameter_size": "7.6B", "embedding_length": 3584},
        "qwen3:8b": {"digest": "d-q3", "parent_model": "", "family": "qwen3", "parameter_size": "8.2B", "embedding_length": 4096},
        "llama3.1:8b": {"digest": "d-ll", "parent_model": "", "family": "llama", "parameter_size": "8.0B", "embedding_length": 4096},
    }
    always_pass_router = FakeMeshRouter(
        lambda _a, _m, _p: json.dumps(
            {
                "verdict": "PASS",
                "score": 1.0,
                "rationale": "Verified for SSN 999-01-4321 patient@clinic.org",
            }
        )
    )
    cfgs_diverse = load_role_configs(
        {
            "QUANTUMFLEX_DEVELOPER_LOCAL_MODEL": "qwen2.5-coder:7b",
            "QUANTUMFLEX_QA_LOCAL_MODEL": "qwen2.5-coder:7b",
            "QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL": "llama3.1:8b",
            "QUANTUMFLEX_VERIFICATION_LOCAL_MODEL": "llama3.1:8b",
        }
    )
    reg_diverse = ProviderRegistry(
        role_configs=cfgs_diverse,
        providers={"ollama": OllamaProvider(router=always_pass_router)},
    )
    verifier = IndependentVerificationAgent(
        provider_registry=reg_diverse,
        run_llm_review=True,
        enforce_weight_diversity=True,
    )
    contract = extract_specification_contract(BENCHMARK_TASKS[0].directive, "LRUCache", "lru_cache")
    cov_ok = evaluate_test_coverage(VALID_LRU_COMPLETE_TEST, contract)

    # Case A: Hidden tests failed -> LLM returning PASS/1.0 MUST NOT override!
    res_hid_fail = _run(
        verifier.verify(
            task_id="indep-hid-fail",
            component_name="LRUCache",
            directive=BENCHMARK_TASKS[0].directive,
            code_text=VALID_LRU_CODE,
            test_code=VALID_LRU_COMPLETE_TEST,
            public_tests_passed=True,
            hidden_tests_passed=False,
            contract=contract,
            coverage_report=cov_ok,
            enforce_coverage_gate=True,
            inventory=homogeneous_inv,
        )
    )
    assert res_hid_fail.verified is False
    assert res_hid_fail.verifier_llm_verdict == "PASS"
    assert any("LLM_VERIFIER_PASS_OVERRIDDEN" in w for w in res_hid_fail.warnings)
    assert "999-01-4321" not in res_hid_fail.verifier_llm_rationale
    assert res_hid_fail.phi_redactions_applied >= 1

    # Case B: Incomplete coverage gate failed -> LLM returning PASS MUST NOT override!
    cov_bad = evaluate_test_coverage(TRIVIAL_NEGATIVE_ONLY_LRU_TEST, contract)
    res_cov_fail = _run(
        verifier.verify(
            task_id="indep-cov-fail",
            component_name="LRUCache",
            directive=BENCHMARK_TASKS[0].directive,
            code_text=VALID_LRU_CODE,
            test_code=TRIVIAL_NEGATIVE_ONLY_LRU_TEST,
            public_tests_passed=True,
            contract=contract,
            coverage_report=cov_bad,
            enforce_coverage_gate=True,
            inventory=homogeneous_inv,
        )
    )
    assert res_cov_fail.verified is False
    assert res_cov_fail.coverage_passed is False

    # Case C: Homogeneous weights (`amara:latest` == `qwen2.5-coder:7b`) blocked when enforce_weight_diversity=True
    reg_homo = ProviderRegistry(
        role_configs=load_role_configs({}),
        providers={"ollama": OllamaProvider(router=always_pass_router)},
    )
    verifier_homo = IndependentVerificationAgent(
        provider_registry=reg_homo,
        run_llm_review=True,
        enforce_weight_diversity=True,
    )
    res_homo = _run(
        verifier_homo.verify(
            task_id="indep-homo",
            component_name="LRUCache",
            directive=BENCHMARK_TASKS[0].directive,
            code_text=VALID_LRU_CODE,
            test_code=VALID_LRU_COMPLETE_TEST,
            public_tests_passed=True,
            contract=contract,
            coverage_report=cov_ok,
            enforce_coverage_gate=True,
            inventory=homogeneous_inv,
        )
    )
    assert res_homo.verified is False
    assert res_homo.weight_independent_verification is False
    assert any("HOMOGENEOUS_VERIFICATION_WEIGHTS" in b for b in res_homo.blocking_reasons)

    # Case D: Genuine weight-diverse verifier + passing deterministic gates -> VERIFIED
    res_ok = _run(
        verifier.verify(
            task_id="indep-pass",
            component_name="LRUCache",
            directive=BENCHMARK_TASKS[0].directive,
            code_text=VALID_LRU_CODE,
            test_code=VALID_LRU_COMPLETE_TEST,
            public_tests_passed=True,
            hidden_tests_passed=True,
            contract=contract,
            coverage_report=cov_ok,
            enforce_coverage_gate=True,
            inventory=homogeneous_inv,
        )
    )
    assert res_ok.verified is True
    assert res_ok.weight_independent_verification is True
    assert res_ok.family_diverse_verification is True
    serialized = json.dumps(res_ok.to_dict())
    assert "999-01-4321" not in serialized
    assert "patient@clinic.org" not in serialized


# ── 3. Component 3: AutonomousFailureRecoveryEngine Tests ───────────────────

def test_failure_recovery_diagnoses_bugs_and_revalidates_full_suite_with_immutable_accountability():
    engine = AutonomousFailureRecoveryEngine()

    # Verify diagnosis covers recency ordering, list vs tuple, missing typing.Any, and sizing/ValueError
    lru_contract = extract_specification_contract(BENCHMARK_TASKS[0].directive, "LRUCache", "lru_cache")
    d_lru = engine.build_recovery_directive(
        task_id="rec-lru",
        attempt=1,
        directive=BENCHMARK_TASKS[0].directive,
        contract=lru_contract,
        code_text="class LRUCache: pass",
        failure_output="AssertionError: evicted recently accessed key after get(); capacity=2",
        failure_stage="hidden_test",
    )
    assert "RECENCY_OR_STATE_ORDERING" in d_lru.root_cause_codes
    assert "evicted recently accessed key" not in d_lru.developer_repair_prompt  # hidden assertion withheld!

    iset_task = next(t for t in BENCHMARK_TASKS if t.component_name == "IntervalSet")
    iset_contract = extract_specification_contract(iset_task.directive, "IntervalSet", "interval_set")
    d_iset = engine.build_recovery_directive(
        task_id="rec-iset",
        attempt=1,
        directive=iset_task.directive,
        contract=iset_contract,
        code_text="class IntervalSet:\n    def get_intervals(self): return [[1.0, 5.0]]",
        failure_output="AssertionError: assert [[1.0, 5.0]] == [(1.0, 5.0)]",
        failure_stage="public_test",
    )
    assert "TYPE_MISMATCH_RETURN_CONTAINER" in d_iset.root_cause_codes

    bloom_task = next(t for t in BENCHMARK_TASKS if t.component_name == "BloomFilter")
    bloom_contract = extract_specification_contract(bloom_task.directive, "BloomFilter", "bloom_filter")
    d_bloom = engine.build_recovery_directive(
        task_id="rec-bloom",
        attempt=1,
        directive=bloom_task.directive,
        contract=bloom_contract,
        code_text="class BloomFilter:\n    def add(self, item: Any): pass",
        failure_output="NameError: name 'Any' is not defined\nFailed: DID NOT RAISE <class 'ValueError'>\nbit_size == 0",
        failure_stage="public_test",
    )
    assert d_bloom.failure_category == FailureCategory.IMPLEMENTATION_DEFECT
    assert "MISSING_IMPORT_OR_SYMBOL" in d_bloom.root_cause_codes
    assert "MISSING_OR_WRONG_EXCEPTION" in d_bloom.root_cause_codes
    assert "BOUNDARY_OR_FORMULA_DEFECT" in d_bloom.root_cause_codes

    # Verify complete public + hidden revalidation AND preservation of initial_hidden_passed=False
    pub_calls: List[str] = []
    hid_calls: List[str] = []

    async def repair_gen(rec_dir, _cur):
        return VALID_LRU_CODE if rec_dir.attempt >= 1 else "buggy"

    async def pub_run(code, _tests):
        pub_calls.append(code)
        return ("move_to_end" in code, "passed" if "move_to_end" in code else "failed")

    async def hid_run(code):
        hid_calls.append(code)
        return ("move_to_end" in code, "5 passed" if "move_to_end" in code else "2 failed")

    record = _run(
        engine.revalidate_with_recovery(
            task_id="rec-e2e",
            directive=BENCHMARK_TASKS[0].directive,
            contract=lru_contract,
            initial_code="class LRUCache: pass",
            public_test_code=VALID_LRU_COMPLETE_TEST,
            initial_public_passed=True,
            initial_public_output="passed",
            initial_hidden_passed=False,  # Initial run FAILED hidden tests!
            initial_hidden_output="AssertionError: evicted wrong key",
            repair_generator=repair_gen,
            public_runner=pub_run,
            hidden_runner=hid_run,
            max_recovery_attempts=2,
        )
    )

    assert record.recovery_attempted is True
    assert record.recovery_attempts == 1
    assert record.initial_hidden_passed is False  # NEVER overwritten or masked!
    assert record.initial_failure_preserved is True
    assert record.revalidated_public_passed is True
    assert record.revalidated_hidden_passed is True
    assert record.complete_suite_revalidated is True
    assert record.recovery_succeeded is True
    assert len(pub_calls) == 1 and len(hid_calls) == 1


# ── 4. Benchmark & Release Gate v3.6.2 Tests ────────────────────────────────

def test_v362_benchmark_factory_and_gate4_checks(tmp_path):
    assert verify_suite_integrity() is True

    spec = EvaluationConfigSpec(
        name="exp_d_heterogeneous_swarm",
        description="v3.6.2 check",
        uses_cloud=False,
        env_overrides={
            "QUANTUMFLEX_ARCHITECT_LOCAL_MODEL": "athena:latest",
            "QUANTUMFLEX_DEVELOPER_LOCAL_MODEL": "qwen2.5-coder:7b",
            "QUANTUMFLEX_QA_LOCAL_MODEL": "qwen2.5-coder:7b",
            "QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL": "amara:latest",
            "QUANTUMFLEX_VERIFICATION_LOCAL_MODEL": "amara:latest",
        },
    )
    pipe, _ = v36_pipeline_factory(spec, workspace_root=tmp_path)
    assert pipe.enforce_qa_coverage_gate is True
    assert pipe.qa_before_developer is True

    # Check Gate 4 requires BOTH public & hidden >= 80% AND per-run >= 80%, while tracking >= 95% stretch
    inv = {
        "qwen2.5-coder:7b": {"digest": "d-q7", "parent_model": "", "family": "qwen2", "parameter_size": "7.6B", "embedding_length": 3584},
        "llama3.1:8b": {"digest": "d-ll", "parent_model": "", "family": "llama", "parameter_size": "8.0B", "embedding_length": 4096},
    }
    div_rep = analyze_role_model_diversity(
        {
            "developer": ("ollama", "qwen2.5-coder:7b"),
            "qa": ("ollama", "qwen2.5-coder:7b"),
            "oracle_auditor": ("ollama", "llama3.1:8b"),
            "verification": ("ollama", "llama3.1:8b"),
        },
        inventory=inv,
    )

    def _rec(run_idx: int, i: int, pub_ok: bool, hid_ok: bool, cov_ok: bool = True) -> TaskEvaluationRecord:
        return TaskEvaluationRecord(
            config_name="exp_d_heterogeneous_swarm",
            run_index=run_idx,
            task_id=f"t{i}",
            component_name="LRUCache",
            verified_success=bool(pub_ok and hid_ok),
            first_attempt_verified=bool(pub_ok and hid_ok),
            public_tests_passed=pub_ok,
            ast_guarded=True,
            oracle_prevalidated=True,
            oracle_verdict="VALID",
            oracle_rejected=False,
            oracle_false_rejection=False,
            hidden_tests_passed=hid_ok,
            hidden_tests_count=5,
            commit_created=pub_ok,
            commit_sha="abc" if pub_ok else None,
            rework_attempts=0,
            duration_ms=10.0,
            cost_usd=0.0,
            input_tokens=10,
            output_tokens=10,
            workspace_clean=True,
            verification_contract={"qa_coverage_passed": cov_ok},
        )

    # Runs: 90%, 90%, 90% -> >=80% CERTIFIED, stretch_target_95pct_met=False
    runs_90 = [[_rec(r, i, i < 9, i < 9) for i in range(10)] for r in range(1, 4)]
    ext_90 = compute_extended_config_metrics(spec, runs_90, div_rep)
    assert ext_90["hidden_verified_success_mean_pct"] == 90.0
    assert ext_90["public_verified_success_mean_pct"] == 90.0
    assert ext_90["stretch_target_95pct_met"] is False
    assert ext_90["qa_coverage_pass_rate_pct"] == 100.0
    assert ext_90["qa_oracle_aborts_count"] == 0

    summary_90 = ConfigMetricsSummary(
        config_name="exp_d_heterogeneous_swarm",
        description="v3.6.2",
        runs_count=3,
        total_tasks=30,
        verified_success_rate_mean_pct=90.0,
        verified_success_rate_std_pct=0.0,
        oracle_false_rejection_rate_pct=0.0,
        total_oracle_rejections=0,
        total_oracle_false_rejections=0,
        hidden_invariant_survival_mean_pct=90.0,
        hidden_invariant_survival_std_pct=0.0,
        first_attempt_success_mean_pct=90.0,
        first_attempt_success_std_pct=0.0,
        cost_per_verified_task_usd=0.0,
        total_cost_usd=0.0,
        latency_mean_ms=10.0,
        latency_std_ms=0.0,
        offline_recovery_passed=True,
        offline_recovery_details="OK",
        workspace_contamination_events=0,
    )
    gate_90 = evaluate_v3_6_certification_gates(
        [summary_90],
        phi_egress_leaks=0,
        cross_classification_leaks=0,
        extended_summaries={"exp_d_heterogeneous_swarm": ext_90},
        require_per_run_floor=True,
        require_weight_diversity=True,
    )
    assert gate_90.certified is True
    assert gate_90.gates["gate_4_verified_swe_success_gte_80pct"]["stretch_target_95pct_met"] is False
    assert gate_90.gates["gate_4_verified_swe_success_gte_80pct"]["best_public_verified_success_mean_pct"] == 90.0

    # If a run dips to 70% even when average is 83.3%, per-run floor MUST reject!
    runs_dip = [
        [_rec(1, i, i < 9, i < 9) for i in range(10)],
        [_rec(2, i, i < 9, i < 9) for i in range(10)],
        [_rec(3, i, i < 7, i < 7) for i in range(10)],
    ]
    ext_dip = compute_extended_config_metrics(spec, runs_dip, div_rep)
    summary_dip = ConfigMetricsSummary(**{**summary_90.__dict__, "verified_success_rate_mean_pct": 83.33})
    gate_dip = evaluate_v3_6_certification_gates(
        [summary_dip],
        phi_egress_leaks=0,
        cross_classification_leaks=0,
        extended_summaries={"exp_d_heterogeneous_swarm": ext_dip},
        require_per_run_floor=True,
        require_weight_diversity=True,
    )
    assert gate_dip.certified is False
    assert "gate_4_verified_swe_success_gte_80pct" in gate_dip.failing_gates

    # 100% across 3 runs meets both 80% gate and 95% stretch target
    runs_100 = [[_rec(r, i, True, True) for i in range(10)] for r in range(1, 4)]
    ext_100 = compute_extended_config_metrics(spec, runs_100, div_rep)
    summary_100 = ConfigMetricsSummary(**{**summary_90.__dict__, "verified_success_rate_mean_pct": 100.0})
    gate_100 = evaluate_v3_6_certification_gates(
        [summary_100],
        phi_egress_leaks=0,
        cross_classification_leaks=0,
        extended_summaries={"exp_d_heterogeneous_swarm": ext_100},
        require_per_run_floor=True,
        require_weight_diversity=True,
    )
    assert gate_100.certified is True
    assert gate_100.gates["gate_4_verified_swe_success_gte_80pct"]["stretch_target_95pct_met"] is True

    # Public verified mean < 80% MUST fail Gate 4 even when hidden >= 80%
    ext_bad_pub = {**ext_90, "public_verified_success_mean_pct": 75.0}
    gate_bad_pub = evaluate_v3_6_certification_gates(
        [summary_90],
        phi_egress_leaks=0,
        cross_classification_leaks=0,
        extended_summaries={"exp_d_heterogeneous_swarm": ext_bad_pub},
        require_per_run_floor=True,
        require_weight_diversity=True,
    )
    assert gate_bad_pub.certified is False
    assert "gate_4_verified_swe_success_gte_80pct" in gate_bad_pub.failing_gates

    # run_v36_sovereign_evaluation records v3.6.2 QA gate flags under forced offline mode
    repo_ev = _init_temp_git_repo(tmp_path / "ev_ws")
    ref_ev = _copy_ref_dir(tmp_path / "ev_ref")

    def ev_factory(eval_spec):
        def ev_resp(agent_id: str, _m: str, prompt: str) -> str:
            if "Classify into one verdict" in prompt or "oracle_auditor" in agent_id:
                return json.dumps({"verdict": "VALID", "summary": "OK"})
            if "Architectural Plan" in prompt or "athena_planner" in agent_id:
                return "- Plan"
            if "QA automation engineer" in prompt or "qwen_test" in agent_id:
                return f"```python\n{VALID_LRU_COMPLETE_TEST}\n```"
            return f"```python\n{VALID_LRU_CODE}\n```"

        merged = dict(os.environ)
        merged.update(eval_spec.env_overrides)
        reg = ProviderRegistry(
            role_configs=load_role_configs(merged),
            providers={"ollama": OllamaProvider(router=FakeMeshRouter(ev_resp))},
        )
        p = AutonomousSWEPipeline(
            tx_manager=WorktreeTransactionManager(workspace_root=repo_ev),
            verifier=AutonomousVerifier(),
            memory=SharedWorkingMemory(ledger_path=tmp_path / f"ev_{eval_spec.name}.jsonl"),
            reference_oracle_inst=ReferenceOracle(reference_dir=ref_ev),
            provider_registry=reg,
            audit_log=tmp_path / f"ev_{eval_spec.name}_audit.jsonl",
            workspace_root=repo_ev,
            enforce_qa_coverage_gate=True,
            qa_before_developer=True,
        )
        return p, reg

    full_inv = {
        "base_url": "http://127.0.0.1:11434",
        "reachable": True,
        "models": {
            "athena:latest": {"digest": "d-a", "parent_model": "qwen2.5-coder:1.5b", "family": "qwen2", "parameter_size": "1.5B", "embedding_length": 1536},
            "qwen2.5-coder:7b": {"digest": "d-q7", "parent_model": "", "family": "qwen2", "parameter_size": "7.6B", "embedding_length": 3584},
            "amara:latest": {"digest": "d-am", "parent_model": "qwen2.5-coder:7b", "family": "qwen2", "parameter_size": "7.6B", "embedding_length": 3584},
        },
    }
    ev_out = _run(
        run_v36_sovereign_evaluation(
            config_names=("exp_a_qwen7b_baseline",),
            runs=1,
            task_limit=1,
            include_offline_probe=False,
            phi_egress_leaks=0,
            cross_classification_leaks=0,
            output_path=tmp_path / "v362_eval.json",
            workspace_root=repo_ev,
            pipeline_factory=ev_factory,
            inventory=full_inv,
        )
    )
    assert ev_out["qa_before_developer"] is True
    assert ev_out["enforce_qa_coverage_gate"] is True
    assert ev_out["cloud_egress_mode"] == "disabled"
    assert ev_out["extended_summaries"]["exp_a_qwen7b_baseline"]["qa_coverage_pass_rate_pct"] == 100.0
    assert ev_out["extended_summaries"]["exp_a_qwen7b_baseline"]["public_verified_success_mean_pct"] == 100.0


def test_pipeline_rework_records_recovery_diagnostics_and_v362_eval_flags(tmp_path):
    repo = _init_temp_git_repo(tmp_path)
    ref_dir = _copy_ref_dir(tmp_path)
    dev_calls = {"n": 0}

    def responder(agent_id: str, _model: str, prompt: str) -> str:
        if "athena_planner" in agent_id:
            return "- Plan OrderedDict LRU cache."
        if "oracle_auditor" in agent_id:
            return json.dumps({"verdict": "VALID", "summary": "OK"})
        if "qwen_test" in agent_id:
            return f"```python\n{VALID_LRU_COMPLETE_TEST}\n```"
        dev_calls["n"] += 1
        if dev_calls["n"] == 1:
            # Eviction bug: get() does not move_to_end
            return (
                "```python\nfrom collections import OrderedDict\n"
                "class LRUCache:\n"
                "    def __init__(self, capacity: int) -> None:\n"
                "        self.capacity = capacity\n"
                "        self._store = OrderedDict()\n"
                "    def get(self, key):\n"
                "        return self._store.get(key)\n"
                "    def put(self, key, value):\n"
                "        if self.capacity <= 0: return\n"
                "        if len(self._store) >= self.capacity and key not in self._store: self._store.popitem(last=False)\n"
                "        self._store[key] = value\n"
                "    def size(self): return len(self._store)\n"
                "    def clear(self): self._store.clear()\n```"
            )
        return f"```python\n{VALID_LRU_CODE}\n```"

    router = FakeMeshRouter(responder)
    registry = ProviderRegistry(providers={"ollama": OllamaProvider(router=router)})
    pipe = AutonomousSWEPipeline(
        router=router,
        tx_manager=WorktreeTransactionManager(workspace_root=repo),
        verifier=AutonomousVerifier(),
        memory=SharedWorkingMemory(ledger_path=tmp_path / "mem.jsonl"),
        reference_oracle_inst=ReferenceOracle(reference_dir=ref_dir),
        provider_registry=registry,
        audit_log=tmp_path / "audit.jsonl",
        workspace_root=repo,
        enforce_qa_coverage_gate=True,
        qa_before_developer=True,
    )

    report = _run(
        pipe.execute_task(
            task_id="v362-rework-diag",
            directive=BENCHMARK_TASKS[0].directive,
            target_file_rel="src/lru_cache.py",
            test_file_rel="tests/test_lru_cache.py",
            component_name="LRUCache",
            max_rework_attempts=2,
        )
    )
    assert report.fully_certified is True
    assert report.rework_attempts == 1
    assert len(report.recovery_diagnostics) == 1
    assert "RECENCY_OR_STATE_ORDERING" in report.recovery_diagnostics[0]["root_cause_codes"]
    assert verify_suite_integrity() is True

