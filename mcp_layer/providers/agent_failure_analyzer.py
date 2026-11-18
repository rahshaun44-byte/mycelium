# mcp_layer/providers/agent_failure_analyzer.py
"""
QuantumFlex v3.6.1 — Deterministic SWE Agent Forensic Failure Analyzer
======================================================================
Performs root-cause autopsies across benchmark telemetry, worktree source/test
artifacts, SharedWorkingMemory plans, and immutable hidden test outcomes.

Categorizes every task execution into actionable engineering failure buckets:
  - VERIFIED_PASS
  - ARCHITECTURE_PLANNING_DEFECT
  - TEST_GENERATION_ORACLE_ABORT   (Gate A/B abort before implementation testing)
  - VERIFICATION_FALSE_ACCEPTANCE  (Committed & verifier approved, hidden tests failed)
  - IMPLEMENTATION_DEFECT
  - REWORK_EXHAUSTION
  - ENVIRONMENT_EXECUTION_ERROR

Reports both task-level hidden survival AND individual hidden invariant survival.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

WORKSPACE_ROOT = Path("/home/quant/mycelium").resolve()


class FailureCategory:
    VERIFIED_PASS = "VERIFIED_PASS"
    ARCHITECTURE_PLANNING_DEFECT = "ARCHITECTURE_PLANNING_DEFECT"
    TEST_GENERATION_ORACLE_ABORT = "TEST_GENERATION_ORACLE_ABORT"
    VERIFICATION_FALSE_ACCEPTANCE = "VERIFICATION_FALSE_ACCEPTANCE"
    IMPLEMENTATION_DEFECT = "IMPLEMENTATION_DEFECT"
    REWORK_EXHAUSTION = "REWORK_EXHAUSTION"
    TEST_GENERATION_DEFECT = "TEST_GENERATION_DEFECT"
    ENVIRONMENT_EXECUTION_ERROR = "ENVIRONMENT_EXECUTION_ERROR"


@dataclass
class TaskAutopsy:
    run_index: int
    task_id: str
    component_name: str
    primary_category: str
    contributing_factors: List[str] = field(default_factory=list)
    oracle_prevalidated: bool = False
    first_attempt_passed: bool = False
    public_tests_passed: bool = False
    verifier_approved: bool = False
    commit_created: bool = False
    hidden_tests_passed: bool = False
    hidden_cases_passed: int = 0
    hidden_cases_total: int = 0
    rework_attempts: int = 0
    duration_sec: float = 0.0
    plan_present: bool = False
    generated_test_count: int = 0
    generated_code_lines: int = 0
    evidence: str = ""
    hidden_failure_excerpt: str = ""


@dataclass
class AutopsySummary:
    source_telemetry: str
    total_executions: int
    task_level_hidden_pass_count: int
    task_level_hidden_pass_pct: float
    invariant_level_passed: int
    invariant_level_total: int
    invariant_level_pass_pct: float
    false_acceptance_count: int
    false_acceptance_rate_of_commits_pct: float
    oracle_abort_count: int
    oracle_abort_pct: float
    rework_entered_count: int
    rework_recovered_count: int
    rework_recovery_rate_pct: float
    category_counts: Dict[str, int]
    per_task_component_summary: Dict[str, Dict[str, Any]]
    autopsies: List[TaskAutopsy] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_telemetry": self.source_telemetry,
            "total_executions": self.total_executions,
            "task_level_hidden_pass_count": self.task_level_hidden_pass_count,
            "task_level_hidden_pass_pct": self.task_level_hidden_pass_pct,
            "invariant_level_passed": self.invariant_level_passed,
            "invariant_level_total": self.invariant_level_total,
            "invariant_level_pass_pct": self.invariant_level_pass_pct,
            "false_acceptance_count": self.false_acceptance_count,
            "false_acceptance_rate_of_commits_pct": self.false_acceptance_rate_of_commits_pct,
            "oracle_abort_count": self.oracle_abort_count,
            "oracle_abort_pct": self.oracle_abort_pct,
            "rework_entered_count": self.rework_entered_count,
            "rework_recovered_count": self.rework_recovered_count,
            "rework_recovery_rate_pct": self.rework_recovery_rate_pct,
            "category_counts": self.category_counts,
            "per_task_component_summary": self.per_task_component_summary,
            "autopsies": [asdict(a) for a in self.autopsies],
        }


def _count_pytest_functions(test_path: Path) -> Tuple[int, str]:
    if not test_path.exists():
        return 0, ""
    text = test_path.read_text(encoding="utf-8", errors="ignore")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return 0, text
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            count += 1
    return count, text


def _inspect_static_defects(code_text: str, test_text: str) -> List[str]:
    factors: List[str] = []
    if code_text:
        if re.search(r":\s*Any\b|->\s*Any\b", code_text) and "import Any" not in code_text:
            factors.append("missing_typing_Any_import_in_src")
        if "self._insert(node)" in code_text and "def _insert(self, key" in code_text:
            factors.append("internal_helper_signature_mismatch(_insert_arity)")
        if "math.log(1 - self.false_positive_rate)" in code_text and "-1 /" in code_text:
            factors.append("defective_bloom_size_formula_evaluates_zero")
        if "for _ in range(10):" in code_text and "hash(item)" in code_text:
            factors.append("duplicate_single_hash_loop_instead_of_independent_hashes")
        if "self.intervals.append([" in code_text:
            factors.append("list_intervals_returned_instead_of_tuple")
    if test_text:
        if "capacity <= 0" in test_text or ("(-1)" in test_text and "(0)" in test_text and "(2)" not in test_text):
            factors.append("tests_cover_zero_negative_capacity_only")
        if "get_intervals" not in test_text and "IntervalSet" in test_text:
            factors.append("tests_omit_get_intervals_and_contains_api")
        if "clear()" not in test_text and "BloomFilter" in test_text:
            factors.append("tests_omit_clear_and_false_positive_bound")
    return factors


def _load_memory_plans(mem_ledger_path: Path) -> Dict[str, str]:
    plans: Dict[str, str] = {}
    if not mem_ledger_path.exists():
        return plans
    for line in mem_ledger_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        key = str(rec.get("key", ""))
        if key.startswith("swe::") and key.endswith("::plan"):
            tid = key.split("::")[1]
            plans[tid] = str((rec.get("value") or {}).get("plan", ""))
    return plans


def _replay_hidden_tests_readonly(
    worktree_dir: Path,
    hidden_test_file: Path,
    pytest_bin: Path,
) -> Tuple[int, int, str]:
    """Executes `hidden_test_file` read-only against `worktree_dir/src` to count exact invariants."""
    src_dir = worktree_dir / "src"
    if not src_dir.exists() or not hidden_test_file.exists():
        return 0, 0, ""
    env = os.environ.copy()
    env["PYTHONPATH"] = f"{src_dir}:{env.get('PYTHONPATH', '')}"
    try:
        res = subprocess.run(
            [str(pytest_bin), str(hidden_test_file), "-v", "--tb=short", "-p", "no:cacheprovider"],
            cwd=str(WORKSPACE_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        out = f"{res.stdout}\n{res.stderr}".strip()
        passed = sum(1 for ln in res.stdout.splitlines() if " PASSED" in ln)
        failed = sum(1 for ln in res.stdout.splitlines() if " FAILED" in ln or " ERROR" in ln)
        return passed, passed + failed, out[-800:]
    except Exception as exc:
        return 0, 0, f"Hidden replay error: {exc}"


def _task_hidden_map(workspace_root: Path) -> Tuple[Dict[str, Path], Dict[str, Tuple[str, str]]]:
    """Builds component -> hidden_test_file and rel paths without executing live code."""
    from scripts.benchmark_v3_4_three_run_certification import BENCHMARK_TASKS

    hidden_map: Dict[str, Path] = {}
    rel_map: Dict[str, Tuple[str, str]] = {}
    for t in BENCHMARK_TASKS:
        hidden_map[t.component_name] = t.hidden_test_file
        rel_map[t.component_name] = (t.target_file_rel, t.test_file_rel)
    return hidden_map, rel_map


def analyze_v34_telemetry(
    telemetry_path: Path = WORKSPACE_ROOT / "logs" / "v3_4_three_run_certification_telemetry.json",
    *,
    worktrees_root: Path = WORKSPACE_ROOT / ".worktrees",
    shared_memory_path: Path = WORKSPACE_ROOT / "logs" / "shared_memory_ledger.jsonl",
    replay_hidden_invariants: bool = True,
) -> AutopsySummary:
    data = json.loads(telemetry_path.read_text(encoding="utf-8"))
    runs = data.get("all_task_runs", [])
    plans = _load_memory_plans(shared_memory_path)
    hidden_map, rel_map = _task_hidden_map(WORKSPACE_ROOT)

    pytest_bin = WORKSPACE_ROOT / "venv" / "bin" / "pytest"
    if not pytest_bin.exists():
        pytest_bin = Path(sys.executable).parent / "pytest"

    # Count total hidden assertions per hidden file once using AST so non-committed runs count toward invariant denominator
    hidden_file_case_counts: Dict[str, int] = {}
    for comp, hpath in hidden_map.items():
        cnt, _ = _count_pytest_functions(hpath)
        hidden_file_case_counts[comp] = cnt

    autopsies: List[TaskAutopsy] = []
    category_counts: Counter[str] = Counter()
    comp_stats: Dict[str, Dict[str, Any]] = {}

    inv_passed_total = 0
    inv_total = 0
    false_acc = 0
    commits_total = 0
    oracle_aborts = 0
    rework_entered = 0
    rework_recovered = 0
    task_hidden_pass = 0

    for run_list in runs:
        for t in run_list:
            run_idx = int(t.get("run_index", 0))
            task_id = str(t.get("task_id", ""))
            comp = str(t.get("component_name", ""))
            oracle_ok = bool(t.get("oracle_prevalidated", False))
            first_ok = bool(t.get("first_attempt_passed", False))
            pub_ok = bool(t.get("final_passed", False))
            ver_ok = bool(t.get("amara_verified", False))
            commit_sha = t.get("commit_sha")
            committed = commit_sha is not None
            hid_ok = bool(t.get("hidden_tests_passed", False))
            rw = int(t.get("rework_attempts", 0))
            dur_s = round(float(t.get("duration_ms", 0.0)) / 1000.0, 2)
            contam = bool(t.get("workspace_contaminated", False))
            attrs = list(t.get("attributions", []) or [])

            wt_dir = worktrees_root / f"qf-agent-{task_id}"
            src_rel, test_rel = rel_map.get(comp, ("", ""))
            src_path = wt_dir / src_rel if src_rel else Path("/nonexistent")
            test_path = wt_dir / test_rel if test_rel else Path("/nonexistent")

            code_text = src_path.read_text(encoding="utf-8", errors="ignore") if src_path.exists() else ""
            code_lines = len(code_text.splitlines()) if code_text else 0
            gen_test_cnt, test_text = _count_pytest_functions(test_path)
            static_factors = _inspect_static_defects(code_text, test_text)

            plan_txt = plans.get(task_id, "")
            plan_present = bool(plan_txt.strip())

            expected_cases = hidden_file_case_counts.get(comp, 0)
            inv_total += expected_cases
            hid_cases_passed = int(t.get("hidden_tests_count", 0) or 0)
            hid_cases_total = expected_cases
            hid_excerpt = ""

            if committed and replay_hidden_invariants and wt_dir.exists() and comp in hidden_map:
                p_cnt, tot_cnt, hid_out = _replay_hidden_tests_readonly(wt_dir, hidden_map[comp], pytest_bin)
                if tot_cnt > 0:
                    hid_cases_passed = p_cnt
                    hid_cases_total = tot_cnt
                hid_excerpt = hid_out

            inv_passed_total += hid_cases_passed
            if hid_ok:
                task_hidden_pass += 1
            if committed:
                commits_total += 1
            if rw > 0:
                rework_entered += 1
                if pub_ok:
                    rework_recovered += 1

            contributing: List[str] = list(static_factors)
            if contam:
                cat = FailureCategory.ENVIRONMENT_EXECUTION_ERROR
                evidence = "Primary workspace contamination detected."
            elif committed and hid_ok and ver_ok:
                cat = FailureCategory.VERIFIED_PASS
                evidence = f"Passed public tests, Amara verification, and all {hid_cases_passed}/{hid_cases_total} hidden invariants."
            elif committed and not hid_ok:
                cat = FailureCategory.VERIFICATION_FALSE_ACCEPTANCE
                false_acc += 1
                contributing.append(f"weak_generated_tests_count={gen_test_cnt}")
                contributing.append(f"hidden_passed={hid_cases_passed}/{hid_cases_total}")
                evidence = (
                    f"False Acceptance: passed {gen_test_cnt} trivial/incomplete public test(s) and Amara verifier "
                    f"after {rw} rework(s), but failed {hid_cases_total - hid_cases_passed}/{hid_cases_total} hidden invariants."
                )
            elif not oracle_ok and rw == 0:
                cat = FailureCategory.TEST_GENERATION_ORACLE_ABORT
                oracle_aborts += 1
                contributing.append("qa_failed_ast_or_reference_oracle_after_repair_budget")
                if plan_present:
                    contributing.append("athena_plan_exists_in_shared_memory")
                else:
                    contributing.append("missing_architectural_plan")
                evidence = (
                    f"Aborted at Gate B (Oracle pre-validation failed after {dur_s:.1f}s before Developer code execution); "
                    "QA tests failed reference implementation across remediation retries."
                )
            elif "TIMEOUT_OR_HANG" in attrs:
                cat = FailureCategory.ENVIRONMENT_EXECUTION_ERROR
                evidence = f"Timeout/hang encountered during rework ({attrs})."
            elif rw > 0 and not pub_ok:
                cat = FailureCategory.REWORK_EXHAUSTION
                evidence = f"Exhausted {rw} rework attempt(s) with attributions {attrs}."
            elif "TEST_DEFECT" in attrs:
                cat = FailureCategory.TEST_GENERATION_DEFECT
                evidence = f"Unrepaired test defect attributions: {attrs}."
            elif not plan_present:
                cat = FailureCategory.ARCHITECTURE_PLANNING_DEFECT
                evidence = "Missing architectural plan."
            else:
                cat = FailureCategory.IMPLEMENTATION_DEFECT
                evidence = f"Implementation failed verification with attributions {attrs}."

            category_counts[cat] += 1
            cs = comp_stats.setdefault(
                comp,
                {
                    "runs": 0,
                    "oracle_aborts": 0,
                    "commits": 0,
                    "hidden_passes": 0,
                    "false_acceptances": 0,
                    "mean_duration_sec": 0.0,
                    "_dur_sum": 0.0,
                },
            )
            cs["runs"] += 1
            cs["oracle_aborts"] += int(cat == FailureCategory.TEST_GENERATION_ORACLE_ABORT)
            cs["commits"] += int(committed)
            cs["hidden_passes"] += int(hid_ok)
            cs["false_acceptances"] += int(cat == FailureCategory.VERIFICATION_FALSE_ACCEPTANCE)
            cs["_dur_sum"] += dur_s
            cs["mean_duration_sec"] = round(cs["_dur_sum"] / cs["runs"], 2)

            autopsies.append(
                TaskAutopsy(
                    run_index=run_idx,
                    task_id=task_id,
                    component_name=comp,
                    primary_category=cat,
                    contributing_factors=contributing,
                    oracle_prevalidated=oracle_ok,
                    first_attempt_passed=first_ok,
                    public_tests_passed=pub_ok,
                    verifier_approved=ver_ok,
                    commit_created=committed,
                    hidden_tests_passed=hid_ok,
                    hidden_cases_passed=hid_cases_passed,
                    hidden_cases_total=hid_cases_total,
                    rework_attempts=rw,
                    duration_sec=dur_s,
                    plan_present=plan_present,
                    generated_test_count=gen_test_cnt,
                    generated_code_lines=code_lines,
                    evidence=evidence,
                    hidden_failure_excerpt=hid_excerpt,
                )
            )

    for cs in comp_stats.values():
        cs.pop("_dur_sum", None)

    n_exec = len(autopsies)
    return AutopsySummary(
        source_telemetry=str(telemetry_path),
        total_executions=n_exec,
        task_level_hidden_pass_count=task_hidden_pass,
        task_level_hidden_pass_pct=round((task_hidden_pass / n_exec * 100.0), 2) if n_exec else 0.0,
        invariant_level_passed=inv_passed_total,
        invariant_level_total=inv_total,
        invariant_level_pass_pct=round((inv_passed_total / inv_total * 100.0), 2) if inv_total else 0.0,
        false_acceptance_count=false_acc,
        false_acceptance_rate_of_commits_pct=round((false_acc / commits_total * 100.0), 2) if commits_total else 0.0,
        oracle_abort_count=oracle_aborts,
        oracle_abort_pct=round((oracle_aborts / n_exec * 100.0), 2) if n_exec else 0.0,
        rework_entered_count=rework_entered,
        rework_recovered_count=rework_recovered,
        rework_recovery_rate_pct=round((rework_recovered / rework_entered * 100.0), 2) if rework_entered else 0.0,
        category_counts=dict(category_counts),
        per_task_component_summary=comp_stats,
        autopsies=autopsies,
    )


if __name__ == "__main__":
    summary = analyze_v34_telemetry()
    out_dict = summary.to_dict()
    print(json.dumps({k: v for k, v in out_dict.items() if k != "autopsies"}, indent=2))
    print("\n=== FALSE ACCEPTANCE & PASS DETAILS ===")
    for a in summary.autopsies:
        if a.commit_created:
            print(
                f"{a.task_id:28s} | {a.primary_category:30s} | hid={a.hidden_cases_passed}/{a.hidden_cases_total} "
                f"| tests={a.generated_test_count} | factors={a.contributing_factors}"
            )
