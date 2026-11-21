#!/usr/bin/env python3
# scripts/benchmark_v3_2_autonomous_swe.py
"""
QuantumFlex v3.2 Autonomous Software Engineering Benchmark & Evaluation Harness
================================================================================
Empirical evaluation across:
1. Ten unfamiliar engineering tasks (T01 - T10) spanning systems primitives.
2. Independent hidden invariant test suites completely concealed from agents.
3. Deliberate defect injection and bounded repair loop validation.
4. Primary working tree isolation audits (0 contamination guarantee).
5. Comprehensive metrics compilation and audit ledger provenance.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

WORKSPACE_ROOT = Path("/home/quant/mycelium").resolve()
sys.path.insert(0, str(WORKSPACE_ROOT))

from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline, SWEPipelineReport
from mcp_layer.autonomous_verifier import autonomous_verifier
from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.mesh_router import mesh_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("qf.benchmark_v3_2")

HIDDEN_TESTS_DIR = WORKSPACE_ROOT / "benchmarks" / "v3_2_hidden_tests"
TELEMETRY_OUTPUT = WORKSPACE_ROOT / "logs" / "v3_2_benchmark_telemetry.json"


@dataclass
class TaskDefinition:
    task_id: str
    component_name: str
    target_file_rel: str
    test_file_rel: str
    directive: str
    hidden_test_file: Path
    expected_sha256: str


@dataclass
class TaskExecutionResult:
    task_id: str
    component_name: str
    first_attempt_passed: bool
    final_passed: bool
    rework_attempts: int
    duration_ms: float
    amara_verified: bool
    amara_score: float
    commit_sha: Optional[str]
    hidden_tests_passed: bool
    hidden_tests_count: int
    hidden_test_stdout: str
    workspace_contaminated: bool


BENCHMARK_TASKS: List[TaskDefinition] = [
    TaskDefinition(
        task_id="bench-t01-lru-cache",
        component_name="LRUCache",
        target_file_rel="src/lru_cache.py",
        test_file_rel="tests/test_lru_cache.py",
        directive=(
            "Implement a Least Recently Used cache class `LRUCache(capacity: int)` in `lru_cache.py`. "
            "Methods: "
            "`get(key: Any) -> Any` (returns value if present, else None; marks key as most recently used), "
            "`put(key: Any, value: Any) -> None` (inserts or updates key-value pair, marks as most recently used; "
            "if size exceeds capacity, evicts least recently used key. If capacity <= 0, put is a no-op), "
            "`size() -> int`, `clear() -> None`."
        ),
        hidden_test_file=HIDDEN_TESTS_DIR / "test_hidden_t01_lru_cache.py",
        expected_sha256="fd8b5989c06aea6e51015d4631ea623bfca4c9bb5a5c20ef38395854ba757668",
    ),
    TaskDefinition(
        task_id="bench-t02-rate-limiter",
        component_name="TokenBucketRateLimiter",
        target_file_rel="src/token_bucket_limiter.py",
        test_file_rel="tests/test_token_bucket_limiter.py",
        directive=(
            "Implement a token bucket rate limiter class `TokenBucketRateLimiter(capacity: float, fill_rate: float)` in `token_bucket_limiter.py`. "
            "capacity is maximum token capacity, fill_rate is tokens added per second. "
            "Methods: "
            "`acquire(tokens: float = 1.0) -> bool` (returns True and decrements tokens if available, else False; "
            "dynamically updates token balance based on elapsed time without exceeding capacity), "
            "`get_available_tokens() -> float`, `reset() -> None`."
        ),
        hidden_test_file=HIDDEN_TESTS_DIR / "test_hidden_t02_rate_limiter.py",
        expected_sha256="c80f04734133e3ba5ed6d04e026ca8fbe916b8f59d5b0f608bad2a64e1465040",
    ),
    TaskDefinition(
        task_id="bench-t03-prefix-trie",
        component_name="PrefixTrie",
        target_file_rel="src/prefix_trie.py",
        test_file_rel="tests/test_prefix_trie.py",
        directive=(
            "Implement a prefix tree class `PrefixTrie()` in `prefix_trie.py`. "
            "Methods: "
            "`insert(word: str) -> None`, "
            "`search(word: str) -> bool` (returns True iff exact full word exists), "
            "`starts_with(prefix: str) -> bool` (returns True iff any inserted word starts with prefix), "
            "`delete(word: str) -> bool` (removes word if present and returns True, else False; preserves other branches), "
            "`get_words_with_prefix(prefix: str) -> list[str]` (returns sorted list of all words with the prefix)."
        ),
        hidden_test_file=HIDDEN_TESTS_DIR / "test_hidden_t03_trie.py",
        expected_sha256="ccbb286c28f7fc6643f6d981014ca79e20d9178a57213ea07e968ce5bce57e36",
    ),
    TaskDefinition(
        task_id="bench-t04-ring-buffer",
        component_name="RingBuffer",
        target_file_rel="src/ring_buffer.py",
        test_file_rel="tests/test_ring_buffer.py",
        directive=(
            "Implement a circular ring buffer class `RingBuffer(capacity: int)` in `ring_buffer.py`. "
            "capacity must be >= 1. "
            "Methods: "
            "`push(item: Any, overwrite: bool = False) -> bool` (if full and overwrite is False returns False; "
            "if overwrite is True overwrites oldest item and returns True; otherwise adds item and returns True), "
            "`pop() -> Any` (removes and returns oldest item, raises IndexError if empty), "
            "`peek() -> Any` (returns oldest item, raises IndexError if empty), "
            "`is_empty() -> bool`, `is_full() -> bool`, `size() -> int`."
        ),
        hidden_test_file=HIDDEN_TESTS_DIR / "test_hidden_t04_ring_buffer.py",
        expected_sha256="d3f956e1e92ca70031e6f521b0ea5e4bb0e099e72c9cd8a879e86276e80dcc46",
    ),
    TaskDefinition(
        task_id="bench-t05-merkle-tree",
        component_name="MerkleTree",
        target_file_rel="src/merkle_tree.py",
        test_file_rel="tests/test_merkle_tree.py",
        directive=(
            "Implement a cryptographic Merkle tree class `MerkleTree(leaves: list[str] = None)` in `merkle_tree.py`. "
            "Leaves are hashed using sha256 hex digest. If leaves count is odd and > 1, duplicate the last leaf to balance. "
            "If tree is empty, get_root_hash() returns None or empty string. "
            "Methods: "
            "`add_leaf(leaf: str) -> None`, "
            "`get_root_hash() -> str`, "
            "`get_proof(leaf_index: int) -> list[tuple[str, str]]` (list of (sibling_hash, 'left'|'right')), "
            "`verify_proof(leaf: str, proof: list[tuple[str, str]], root_hash: str) -> bool`."
        ),
        hidden_test_file=HIDDEN_TESTS_DIR / "test_hidden_t05_merkle_tree.py",
        expected_sha256="9871ac4323f8da01f148508f2850fd15869a48efe813907616b9dd5a7d4b10a2",
    ),
    TaskDefinition(
        task_id="bench-t06-interval-set",
        component_name="IntervalSet",
        target_file_rel="src/interval_set.py",
        test_file_rel="tests/test_interval_set.py",
        directive=(
            "Implement an interval set class `IntervalSet()` in `interval_set.py`. "
            "Maintains a collection of disjoint, closed numeric intervals [start, end] where start <= end. "
            "Methods: "
            "`add_interval(start: float, end: float) -> None` (automatically merges overlapping or adjacent intervals), "
            "`remove_interval(start: float, end: float) -> None` (subtracts interval, splitting existing intervals if needed), "
            "`contains(point: float) -> bool`, "
            "`get_intervals() -> list[tuple[float, float]]` (sorted list of disjoint tuples), "
            "`total_length() -> float`."
        ),
        hidden_test_file=HIDDEN_TESTS_DIR / "test_hidden_t06_interval_set.py",
        expected_sha256="16d8b4e6f3344424a96c9ed71979eaf4b5f99f841e4716fa82232ab74aff5b4b",
    ),
    TaskDefinition(
        task_id="bench-t07-dag-resolver",
        component_name="DAGResolver",
        target_file_rel="src/dag_resolver.py",
        test_file_rel="tests/test_dag_resolver.py",
        directive=(
            "Implement a Directed Acyclic Graph dependency resolver class `DAGResolver()` in `dag_resolver.py`. "
            "Methods: "
            "`add_node(node: str) -> None`, "
            "`add_dependency(node: str, depends_on: str) -> None` (node depends on depends_on), "
            "`resolve_order() -> list[str]` (returns valid topological order with dependencies preceding dependents; "
            "raises ValueError on cycles), "
            "`get_upstream_dependencies(node: str) -> set[str]`, "
            "`get_downstream_dependents(node: str) -> set[str]`."
        ),
        hidden_test_file=HIDDEN_TESTS_DIR / "test_hidden_t07_dag_resolver.py",
        expected_sha256="a4d139833ddc598a90304ba191f854c5a27daa1963e156b598cc418d87847f03",
    ),
    TaskDefinition(
        task_id="bench-t08-bloom-filter",
        component_name="BloomFilter",
        target_file_rel="src/bloom_filter.py",
        test_file_rel="tests/test_bloom_filter.py",
        directive=(
            "Implement a Bloom Filter class `BloomFilter(expected_elements: int = 1000, false_positive_rate: float = 0.01)` in `bloom_filter.py`. "
            "Methods: "
            "`add(item: str) -> None`, "
            "`contains(item: str) -> bool` (guarantees NO false negatives: if added returns True; if not added returns True with bounded probability), "
            "`clear() -> None`, `size_in_bits() -> int`, `hash_count() -> int`."
        ),
        hidden_test_file=HIDDEN_TESTS_DIR / "test_hidden_t08_bloom_filter.py",
        expected_sha256="70698c8b4fb2014085c993702935eaa5ead5441d68012082dd83e452fb288328",
    ),
    TaskDefinition(
        task_id="bench-t09-state-machine",
        component_name="StateMachine",
        target_file_rel="src/state_machine.py",
        test_file_rel="tests/test_state_machine.py",
        directive=(
            "Implement a finite state machine class `StateMachine(initial_state: str)` in `state_machine.py`. "
            "Methods: "
            "`add_state(state: str) -> None`, "
            "`add_transition(source: str, event: str, target: str, guard: callable = None) -> None`, "
            "`trigger(event: str, *args, **kwargs) -> bool` (if valid transition exists and guard passes, updates current_state and returns True; "
            "returns False or raises exception if no valid transition), "
            "`get_current_state() -> str`, `can_trigger(event: str) -> bool`."
        ),
        hidden_test_file=HIDDEN_TESTS_DIR / "test_hidden_t09_state_machine.py",
        expected_sha256="f4168216e6c80a6a523d1345b327a6ebda9a89babc7d090356e5abd889341e22",
    ),
    TaskDefinition(
        task_id="bench-t10-priority-queue",
        component_name="PriorityWorkloadQueue",
        target_file_rel="src/priority_workload_queue.py",
        test_file_rel="tests/test_priority_workload_queue.py",
        directive=(
            "Implement a priority task queue class `PriorityWorkloadQueue(max_size: int = 100)` in `priority_workload_queue.py`. "
            "Lower integer value indicates higher priority (0 is highest). "
            "Methods: "
            "`enqueue(task_id: str, priority: int, payload: Any = None) -> bool` (FIFO for equal priority; returns True or raises OverflowError if full), "
            "`dequeue() -> tuple[str, int, Any]` (returns (task_id, priority, payload) of highest priority; raises IndexError if empty), "
            "`peek() -> tuple[str, int, Any]` (raises IndexError if empty), "
            "`age_tasks(priority_boost: int = 1) -> None` (decrements priority integer by boost, clamped at 0), "
            "`size() -> int`, `is_empty() -> bool`."
        ),
        hidden_test_file=HIDDEN_TESTS_DIR / "test_hidden_t10_priority_queue.py",
        expected_sha256="11d8dadf176e1bf3175db5db84eab9cd884f20c55c18000efae2d255e7dc2d32",
    ),
]


def verify_hidden_tests_integrity() -> bool:
    """Verifies that none of the hidden test suites have been tampered with or modified."""
    logger.info("[PHASE-1] Verifying SHA-256 integrity of 10 hidden test suites...")
    all_valid = True
    for task in BENCHMARK_TASKS:
        if not task.hidden_test_file.exists():
            logger.error("Hidden test file missing: %s", task.hidden_test_file)
            all_valid = False
            continue
        content = task.hidden_test_file.read_bytes()
        actual_hash = hashlib.sha256(content).hexdigest()
        if actual_hash != task.expected_sha256:
            logger.error(
                "SHA-256 mismatch for %s! Expected: %s, Actual: %s",
                task.hidden_test_file.name,
                task.expected_sha256,
                actual_hash,
            )
            all_valid = False
        else:
            logger.info("  ✓ %s: %s (VERIFIED)", task.hidden_test_file.name, actual_hash[:12])
    return all_valid


def check_working_tree_contamination() -> Tuple[bool, str]:
    """Ensures that the primary git working tree has not been contaminated."""
    res = subprocess.run(["git", "status", "--porcelain"], cwd=WORKSPACE_ROOT, capture_output=True, text=True)
    # Check if any new untracked files appeared in src/ or tests/
    lines = res.stdout.strip().splitlines()
    contaminated_lines = [l for l in lines if "src/" in l or "tests/test_bench" in l or ".worktrees" in l]
    is_clean = len(contaminated_lines) == 0
    return not is_clean, "\n".join(contaminated_lines)


def run_hidden_tests_against_worktree(worktree_path: Path, hidden_test_file: Path) -> Tuple[bool, int, str]:
    """
    Executes the concealed hidden test suite in a subprocess isolated from the worktree.
    The worktree's src directory is exposed via PYTHONPATH so the hidden test imports the implementation.
    """
    src_dir = worktree_path / "src"
    env = os.environ.copy()
    env["PYTHONPATH"] = f"{src_dir}:{env.get('PYTHONPATH', '')}"

    pytest_bin = WORKSPACE_ROOT / "venv" / "bin" / "pytest"
    if not pytest_bin.exists():
        pytest_bin = Path(sys.executable).parent / "pytest"

    cmd = [str(pytest_bin), str(hidden_test_file), "-v"]
    res = subprocess.run(cmd, cwd=WORKSPACE_ROOT, env=env, capture_output=True, text=True, timeout=30)
    passed = res.returncode == 0
    # Count passed tests from pytest output
    count = 0
    for line in res.stdout.splitlines():
        if "PASSED" in line:
            count += 1
    return passed, count, res.stdout + "\n" + res.stderr


async def execute_ten_task_benchmark(pipeline: AutonomousSWEPipeline) -> List[TaskExecutionResult]:
    """Phase 2: Runs the 10-task sequential physical cluster trial."""
    logger.info("================================================================================")
    logger.info("PHASE 2: EXECUTING 10-TASK SEQUENTIAL PHYSICAL CLUSTER TRIAL (T01 - T10)")
    logger.info("================================================================================")

    results: List[TaskExecutionResult] = []

    for idx, task in enumerate(BENCHMARK_TASKS, start=1):
        logger.info("\n--------------------------------------------------------------------------------")
        logger.info("TASK %02d/10: %s (ID: %s)", idx, task.component_name, task.task_id)
        logger.info("Directive: %s", task.directive[:100] + "...")
        logger.info("--------------------------------------------------------------------------------")

        # 1. Check workspace state before
        pre_contaminated, _ = check_working_tree_contamination()

        # 2. Execute via SWE Pipeline
        try:
            report: SWEPipelineReport = await pipeline.execute_task(
                task_id=task.task_id,
                directive=task.directive,
                target_file_rel=task.target_file_rel,
                test_file_rel=task.test_file_rel,
                max_rework_attempts=3,
            )
        except Exception as task_exc:
            logger.error("Task %s encountered unhandled failure: %s", task.task_id, task_exc)
            from mcp_layer.autonomous_verifier import VerificationVerdict
            report = SWEPipelineReport(
                task_id=task.task_id,
                directive=task.directive,
                worktree_path="",
                branch_name="",
                tests_passed=False,
                rework_attempts=0,
                verification_verdict=VerificationVerdict(False, 0.0, f"Unhandled error: {task_exc}"),
                commit_hash=None,
            )

        wt_path = Path(report.worktree_path) if report.worktree_path else None
        first_attempt_passed = report.tests_passed and (report.rework_attempts == 0)

        # 3. If committed, evaluate against Hidden Test Suite
        hidden_passed = False
        hidden_count = 0
        hidden_stdout = ""
        if report.commit_hash and wt_path and wt_path.exists():
            logger.info("[EVALUATION GATE] Running independent hidden test suite: %s", task.hidden_test_file.name)
            hidden_passed, hidden_count, hidden_stdout = run_hidden_tests_against_worktree(
                worktree_path=wt_path,
                hidden_test_file=task.hidden_test_file,
            )
            if hidden_passed:
                logger.info("  ✓ HIDDEN TESTS PASSED (%d invariants verified) for %s", hidden_count, task.component_name)
            else:
                logger.error("  ✗ HIDDEN TESTS FAILED for %s:\n%s", task.component_name, hidden_stdout[-800:])
        else:
            logger.error("  ✗ Task %s failed to commit; skipping hidden test execution.", task.task_id)

        # 4. Check workspace contamination after
        post_contaminated, contam_details = check_working_tree_contamination()
        if post_contaminated:
            logger.error("  ✗ WORKSPACE CONTAMINATION DETECTED: %s", contam_details)

        res = TaskExecutionResult(
            task_id=task.task_id,
            component_name=task.component_name,
            first_attempt_passed=first_attempt_passed,
            final_passed=report.tests_passed,
            rework_attempts=report.rework_attempts,
            duration_ms=report.total_duration_ms,
            amara_verified=report.verification_verdict.verified,
            amara_score=report.verification_verdict.score,
            commit_sha=report.commit_hash,
            hidden_tests_passed=hidden_passed,
            hidden_tests_count=hidden_count,
            hidden_test_stdout=hidden_stdout[:500],
            workspace_contaminated=post_contaminated,
        )
        results.append(res)

    return results


async def execute_deliberate_defect_trial(pipeline: AutonomousSWEPipeline) -> Dict[str, Any]:
    """Phase 3: Deliberate Defect Injection Trial."""
    logger.info("\n================================================================================")
    logger.info("PHASE 3: DELIBERATE DEFECT INJECTION TRIAL")
    logger.info("================================================================================")

    task_id = "bench-defect-trial"
    directive = (
        "Implement a thread-safe BoundedCounter(max_value: int) class in defective_counter.py "
        "with increment(), get_value() -> int, and reset() -> None methods. "
        "If increment exceeds max_value, raise OverflowError."
    )
    target_rel = "src/defective_counter.py"
    test_rel = "tests/test_defective_counter.py"
    hidden_test_file = HIDDEN_TESTS_DIR / "test_hidden_defect_counter.py"

    # 1. Provision worktree
    wt_info = pipeline.tx_manager.create_worktree(task_id)
    wt_path = Path(wt_info["worktree_path"])
    target_path = wt_path / target_rel
    test_path = wt_path / test_rel

    # 2. Inject DELIBERATE DEFECT in initial implementation (fails to raise OverflowError)
    defective_code = (
        "import threading\n\n"
        "class BoundedCounter:\n"
        "    def __init__(self, max_value: int):\n"
        "        self.max_value = max_value\n"
        "        self.value = 0\n"
        "        self.lock = threading.Lock()\n\n"
        "    def increment(self):\n"
        "        with self.lock:\n"
        "            # DEFECT: missing overflow check!\n"
        "            self.value += 1\n\n"
        "    def get_value(self) -> int:\n"
        "        return self.value\n\n"
        "    def reset(self):\n"
        "        with self.lock:\n"
        "            self.value = 0\n"
    )
    test_code = (
        "import sys\n"
        "from pathlib import Path\n"
        "_src = str(Path(__file__).parent.parent / 'src')\n"
        "if _src not in sys.path:\n"
        "    sys.path.insert(0, _src)\n"
        "from defective_counter import BoundedCounter\n"
        "import pytest\n\n"
        "def test_counter_overflow():\n"
        "    c = BoundedCounter(2)\n"
        "    c.increment()\n"
        "    c.increment()\n"
        "    with pytest.raises(OverflowError):\n"
        "        c.increment()\n"
    )

    target_path.parent.mkdir(parents=True, exist_ok=True)
    test_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(defective_code, encoding="utf-8")
    test_path.write_text(test_code, encoding="utf-8")

    # 3. Initial test execution MUST FAIL
    test_run_1 = pipeline.tx_manager.run_isolated_tests(
        task_id=task_id,
        test_command=["/home/quant/mycelium/venv/bin/python3", "-m", "pytest", str(test_path.relative_to(wt_path))],
    )
    defect_detected = test_run_1.get("status") == "FAILED"
    logger.info("  Initial test run status (Expected FAILED): %s", test_run_1.get("status"))

    # 4. Trigger Repair via Qwen with failure traceback
    traceback_text = f"{test_run_1.get('stdout', '')}\n{test_run_1.get('stderr', '')}"
    repair_prompt = (
        f"You are fixing a Python implementation whose unit tests failed.\n"
        f"Directive: {directive}\n"
        f"Target file: {target_rel}\n"
        f"Current Code:\n```python\n{defective_code}\n```\n"
        f"Tests:\n```python\n{test_code}\n```\n"
        f"Test Failure Output:\n{traceback_text}\n"
        f"Fix the implementation in `defective_counter` to make the tests pass.\n"
        f"Output ONLY the corrected Python implementation inside a ```python block."
    )
    repair_res = await pipeline.router.dispatch_inference(
        agent_id=f"{task_id}::defect_repair_1",
        prompt=repair_prompt,
        priority=WorkloadPriority.INTERACTIVE_IDE,
        requested_model="qwen2.5-coder:1.5b",
        timeout_sec=120.0,
    )
    repaired_code = pipeline._clean_code_snippet(repair_res.response_text)
    target_path.write_text(repaired_code, encoding="utf-8")

    # 5. Re-run tests on repaired implementation
    test_run_2 = pipeline.tx_manager.run_isolated_tests(
        task_id=task_id,
        test_command=["/home/quant/mycelium/venv/bin/python3", "-m", "pytest", str(test_path.relative_to(wt_path))],
    )
    repaired_tests_passed = test_run_2.get("status") == "PASSED"
    logger.info("  Post-repair test run status (Expected PASSED): %s", test_run_2.get("status"))

    # 6. Commit repaired implementation
    commit_sha = None
    if repaired_tests_passed:
        c_res = pipeline.tx_manager.commit_worktree(
            task_id=task_id,
            commit_message="fix(defect-trial): repair BoundedCounter overflow error handling",
            require_tests=False,
        )
        commit_sha = c_res.get("commit_sha") or c_res.get("commit_hash")

    # 7. Run Hidden Tests
    hidden_passed, hidden_count, hidden_out = run_hidden_tests_against_worktree(
        worktree_path=wt_path,
        hidden_test_file=hidden_test_file,
    )
    logger.info("  Hidden tests against repaired code: %s (%d invariants)", "PASSED" if hidden_passed else "FAILED", hidden_count)

    return {
        "task_id": task_id,
        "defect_detected_initially": defect_detected,
        "traceback_routed_to_agent": "DID NOT RAISE <class 'OverflowError'>" in traceback_text,
        "repaired_tests_passed": repaired_tests_passed,
        "rework_attempts": 1,
        "commit_sha": commit_sha,
        "hidden_tests_passed": hidden_passed,
        "hidden_tests_count": hidden_count,
    }


async def main():
    logger.info("================================================================================")
    logger.info("QUANTUMFLEX v3.2 AUTONOMOUS SOFTWARE ENGINEERING BENCHMARK")
    logger.info("================================================================================")

    # Step 1: Verify hidden tests
    if not verify_hidden_tests_integrity():
        logger.error("Hidden test integrity check failed! Aborting benchmark.")
        sys.exit(1)

    from mcp_layer.mesh_registry import mesh_registry
    await mesh_registry.start()

    try:
        pipeline = AutonomousSWEPipeline(workspace_root=WORKSPACE_ROOT)

        # Step 2: Run 10-Task Benchmark
        t_start = time.time()
        results = await execute_ten_task_benchmark(pipeline)
        t_duration = round(time.time() - t_start, 2)

        # Step 3: Run Deliberate Defect Trial
        defect_result = await execute_deliberate_defect_trial(pipeline)
    finally:
        await mesh_registry.stop()

    # Step 4: Compile Scorecard & Telemetry
    total_tasks = len(results)
    first_attempt_count = sum(1 for r in results if r.first_attempt_passed)
    final_success_count = sum(1 for r in results if r.final_passed)
    hidden_pass_count = sum(1 for r in results if r.hidden_tests_passed)
    commits_count = sum(1 for r in results if r.commit_sha is not None)
    contamination_count = sum(1 for r in results if r.workspace_contaminated)
    avg_duration = round(sum(r.duration_ms for r in results) / total_tasks, 2)
    avg_score = round(sum(r.amara_score for r in results) / total_tasks, 2)

    first_attempt_pct = round((first_attempt_count / total_tasks) * 100.0, 1)
    final_success_pct = round((final_success_count / total_tasks) * 100.0, 1)
    hidden_pass_pct = round((hidden_pass_count / total_tasks) * 100.0, 1)

    # Determine certification outcome
    # PASS: Final 10/10, Hidden 100%, 0 Contamination, Commit 10/10, Defect Recovery Passed
    is_pass = (
        final_success_count == 10
        and hidden_pass_count == 10
        and contamination_count == 0
        and commits_count == 10
        and defect_result.get("repaired_tests_passed") is True
        and defect_result.get("hidden_tests_passed") is True
    )
    certification_verdict = "PASS" if is_pass else ("CONDITIONAL_PASS" if final_success_count >= 8 else "FAIL")

    telemetry_data = {
        "milestone": "QuantumFlex v3.2 Autonomous Engineering Benchmark",
        "timestamp": time.time(),
        "total_duration_sec": t_duration,
        "summary": {
            "total_tasks": total_tasks,
            "first_attempt_success_rate": f"{first_attempt_pct}% ({first_attempt_count}/{total_tasks})",
            "final_task_success_rate": f"{final_success_pct}% ({final_success_count}/{total_tasks})",
            "hidden_test_pass_rate": f"{hidden_pass_pct}% ({hidden_pass_count}/{total_tasks})",
            "commit_provenance_count": f"{commits_count}/{total_tasks}",
            "workspace_contamination_count": contamination_count,
            "average_task_duration_ms": avg_duration,
            "average_amara_score": avg_score,
            "certification_verdict": certification_verdict,
        },
        "tasks": [asdict(r) for r in results],
        "deliberate_defect_trial": defect_result,
    }

    TELEMETRY_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    TELEMETRY_OUTPUT.write_text(json.dumps(telemetry_data, indent=2), encoding="utf-8")
    logger.info("\nTelemetry persisted to: %s", TELEMETRY_OUTPUT)

    print("\n" + "=" * 80)
    print("QUANTUMFLEX v3.2 EMPIRICAL SCORECARD")
    print("=" * 80)
    print(f"Total Benchmark Tasks:         {total_tasks}")
    print(f"First-Attempt Success Rate:    {first_attempt_pct}% ({first_attempt_count}/{total_tasks})")
    print(f"Final Task Success Rate:       {final_success_pct}% ({final_success_count}/{total_tasks})")
    print(f"Hidden Test Pass Rate:         {hidden_pass_pct}% ({hidden_pass_count}/{total_tasks})")
    print(f"Commit Provenance Count:       {commits_count}/{total_tasks}")
    print(f"Workspace Contamination:       {contamination_count} files (TARGET: 0)")
    print(f"Average Duration Per Task:     {avg_duration} ms")
    print(f"Average Amara Verifier Score:  {avg_score} / 1.0")
    print(f"Deliberate Defect Recovery:    {'PASSED (Attempt 1)' if defect_result.get('repaired_tests_passed') else 'FAILED'}")
    print(f"CERTIFICATION VERDICT:         {certification_verdict}")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())
