#!/usr/bin/env python3
# scripts/benchmark_v3_6_3_empirical_validation.py
"""
QuantumFlex v3.6.3 — Empirical Validation & Controlled Certification Harness
============================================================================
Executes the 6-step v3.6.3 experimental protocol without altering any frozen
Baseline 1.0 module, v3.4 evidence artifact, or immutable hidden test:

  Stage 1 & 2 (--stage qa):
    Runs all 10 benchmark specifications (T01-T10) through the blind v3.6.2
    QATestArchitect -> Gate A (AST + Coverage) -> Gate B (OracleAuditor) pipeline
    against live local Ollama and measures Gate B Oracle-abort reduction vs v3.4.

  Stage 3 (--stage verifier):
    Validates IndependentVerificationAgent (weight-diversity check + local LLM
    verifier + deterministic non-override gates) against deliberately defective
    implementations and clean reference implementations.

  Stage 4 (--stage recovery):
    Validates AutonomousFailureRecoveryEngine diagnosis, SpecificationContract-
    aligned Developer repair, and complete public + hidden revalidation while
    preserving immutable initial_hidden_passed=False accountability.

  Stage 5 & 6 (--stage benchmark):
    Runs 3 independent 10-task runs (30 executions) via v3.6.2 pipeline with
    blind QA-before-Developer and coverage gating enabled, compares against
    frozen v3.4 metrics, and produces a release gate verdict.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

WORKSPACE_ROOT = Path("/home/quant/mycelium").resolve()
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from mcp_layer.ast_guard import ASTGuard
from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline
from mcp_layer.autonomous_verifier import AutonomousVerifier
from mcp_layer.mesh_registry import mesh_registry
from mcp_layer.providers import (
    AutonomousFailureRecoveryEngine,
    IndependentVerificationAgent,
    OracleAuditor,
    OracleVerdict,
    ProviderConfigError,
    ProviderRegistry,
    ProviderRole,
    QATestArchitect,
    load_role_configs,
)
from mcp_layer.providers.agent_failure_analyzer import analyze_v34_telemetry
from mcp_layer.providers.model_diversity_analyzer import (
    analyze_role_model_diversity,
    fetch_ollama_inventory,
)
from mcp_layer.reference_oracle import ReferenceOracle
from scripts.benchmark_v3_4_three_run_certification import (
    BENCHMARK_TASKS,
    REF_IMPL_DIR,
    TELEMETRY_OUTPUT as V34_TELEMETRY_PATH,
    TaskDefinition,
    verify_suite_integrity,
)
from scripts.benchmark_v3_5_hybrid_evaluation import run_hidden_tests_against_worktree
from scripts.benchmark_v3_6_sovereign_evaluation import (
    build_v36_config_spec,
    run_v36_sovereign_evaluation,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("qf.v3_6_3")

LOGS_DIR = WORKSPACE_ROOT / "logs"


def _extract_python_code(raw_text: str) -> str:
    if "```" in raw_text:
        parts = raw_text.split("```")
        for i in range(1, len(parts), 2):
            snippet = parts[i]
            lines = snippet.splitlines()
            if lines and lines[0].strip().lower() in ("python", "py", ""):
                return "\n".join(lines[1:]).strip()
            return snippet.strip()
    return raw_text.strip()


def _prepare_test_imports(test_code: str, module_name: str, src_rel: str = "src") -> str:
    cleaned = test_code.strip()
    if "sys.path.insert" in cleaned:
        return cleaned
    preamble = (
        "import sys\n"
        "from pathlib import Path\n"
        f"_src_dir = str((Path(__file__).parent.parent / '{src_rel}').resolve())\n"
        "if _src_dir not in sys.path:\n"
        "    sys.path.insert(0, _src_dir)\n"
        f"from {module_name} import *\n\n"
    )
    lines = [l for l in cleaned.splitlines() if not l.startswith(f"from {module_name} import")]
    return preamble + "\n".join(lines).strip()


# ── Stage 1 & 2: Live Blind QA Architect & Gate B Oracle-Abort Measurement ──


async def _warmup_ollama_node(endpoint: str, model: str, node_label: str) -> Dict[str, Any]:
    """Pre-loads a local Ollama model and records exact load_duration vs generation latency."""
    import httpx

    t0 = time.monotonic()
    info: Dict[str, Any] = {
        "node": node_label,
        "endpoint": endpoint,
        "model": model,
        "warmed": False,
        "model_load_ms": 0.0,
        "eval_ms": 0.0,
        "total_warmup_ms": 0.0,
    }
    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(
                f"{endpoint.rstrip('/')}/api/generate",
                json={
                    "model": model,
                    "prompt": "ok",
                    "stream": False,
                    "options": {"num_predict": 1},
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            info["warmed"] = True
            info["model_load_ms"] = round(float(payload.get("load_duration", 0)) / 1e6, 2)
            info["eval_ms"] = round(float(payload.get("eval_duration", 0)) / 1e6, 2)
            info["total_warmup_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"{type(exc).__name__}: {exc}"
        info["total_warmup_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
    return info


def _get_source_revision() -> str:
    import subprocess

    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(WORKSPACE_ROOT),
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        dirty = bool(
            subprocess.check_output(
                ["git", "status", "--porcelain", "--", "mcp_layer/providers/", "mcp_layer/autonomous_swe_pipeline.py"],
                cwd=str(WORKSPACE_ROOT),
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        )
        return f"{sha}{'-dirty' if dirty else ''}"
    except Exception:
        return "unknown"


async def run_stage12_live_qa_validation(
    *,
    qa_model: Optional[str] = None,
    auditor_model: Optional[str] = None,
    output_path: Path = LOGS_DIR / "v3_6_3_stage12_qa_validation.json",
    task_limit: Optional[int] = None,
    timeout_sec: float = 240.0,
    fresh: bool = False,
) -> Dict[str, Any]:
    if not verify_suite_integrity():
        raise RuntimeError("Hidden test suite integrity check failed.")

    prev_egress = os.environ.get("QUANTUMFLEX_CLOUD_EGRESS")
    os.environ["QUANTUMFLEX_CLOUD_EGRESS"] = "disabled"
    started_mesh = False
    campaign_t0 = time.monotonic()
    source_revision = _get_source_revision()
    try:
        resolved_qa_model = qa_model or "qwen2.5-coder:7b"
        resolved_auditor_model = auditor_model or "qwen2.5-coder:1.5b"

        env = dict(os.environ)
        env["QUANTUMFLEX_QA_PROVIDER"] = "ollama"
        env["QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER"] = "ollama"
        env["QUANTUMFLEX_QA_LOCAL_MODEL"] = resolved_qa_model
        env["QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL"] = resolved_auditor_model

        cfgs = load_role_configs(env)
        registry = ProviderRegistry(role_configs=cfgs)
        registry.assert_valid()

        ast_guard_inst = ASTGuard()
        oracle_inst = ReferenceOracle(reference_dir=REF_IMPL_DIR)
        auditor = OracleAuditor(
            provider_registry=registry,
            reference_oracle_inst=oracle_inst,
            ast_guard_inst=ast_guard_inst,
        )
        qa_arch = QATestArchitect()

        await mesh_registry.start()
        started_mesh = True

        # Pre-warm both local Ollama nodes so model load latency is measured separately from generation
        qa_warmup, auditor_warmup = await asyncio.gather(
            _warmup_ollama_node("http://127.0.0.1:11434", resolved_qa_model, "qfx-yoga"),
            _warmup_ollama_node("http://100.110.134.92:11434", resolved_auditor_model, "g6pro"),
        )
        warmup_telemetry = {"qa_node": qa_warmup, "auditor_node": auditor_warmup}
        logger.info(
            "[STAGE12] Warmup complete | qfx-yoga (%s): load=%.1fms total=%.1fms | g6pro (%s): load=%.1fms total=%.1fms",
            resolved_qa_model,
            qa_warmup["model_load_ms"],
            qa_warmup["total_warmup_ms"],
            resolved_auditor_model,
            auditor_warmup["model_load_ms"],
            auditor_warmup["total_warmup_ms"],
        )

        tasks = list(BENCHMARK_TASKS[:task_limit]) if task_limit else list(BENCHMARK_TASKS)
        cached_passed: Dict[str, Dict[str, Any]] = {}
        if not fresh and output_path.exists():
            try:
                prev_data = json.loads(output_path.read_text(encoding="utf-8"))
                for prev_t in prev_data.get("tasks", []):
                    if (
                        isinstance(prev_t, dict)
                        and prev_t.get("overall_qa_passed") is True
                        and prev_t.get("source_revision") == source_revision
                    ):
                        cached_passed[str(prev_t["task_id"])] = prev_t
            except Exception:
                cached_passed = {}
        per_task_results: List[Dict[str, Any]] = []

        for task in tasks:
            if task.task_id in cached_passed:
                rec = dict(cached_passed[task.task_id])
                rec["source"] = "checkpoint"
                per_task_results.append(rec)
                logger.info(
                    "[STAGE12] %s (%s): resumed cached passed=True | cov=%.2f (%d tests) | oracle=%s",
                    task.task_id,
                    task.component_name,
                    float(rec.get("coverage_score", 1.0)),
                    int(rec.get("total_test_functions", 3)),
                    rec.get("oracle_verdict", "VALID"),
                )
                continue
            t0 = time.monotonic()
            mod_name = Path(task.target_file_rel).stem
            src_parent = str(Path(task.target_file_rel).parent)
            contract = qa_arch.extract_specification_contract(
                task.directive, task.component_name, mod_name
            )
            prompt = qa_arch.build_qa_generation_prompt(contract, task.directive)
            gen = await registry.generate_for_role(
                ProviderRole.QA_GENERATOR,
                prompt=prompt,
                timeout_sec=timeout_sec,
                task_id=f"v363-qa-{task.task_id}",
                agent_id=f"v363-qa-{task.task_id}::qwen_test",
            )
            qa_initial_generation_ms = round(float(gen.latency_ms or 0.0), 2)
            qa_target_node = gen.target_node
            cur_test = _prepare_test_imports(_extract_python_code(gen.text), mod_name, src_parent)
            qa_prov, used_qa_model = gen.provider, gen.model

            # Gate A: ASTGuard + Coverage Gate
            ast_res = ast_guard_inst.validate_test_code(cur_test, task.component_name, mod_name)
            cov_rep = qa_arch.evaluate_test_coverage(cur_test, contract)
            initial_cov = cov_rep

            gate_a_repairs = 0
            gate_a_repair_ms = 0.0
            gate_b_repairs = 0
            gate_b_repair_ms = 0.0
            auditor_llm_ms = 0.0
            reference_oracle_ms = 0.0
            auditor_target_node: Optional[str] = None
            deterministic_pruned = False
            removed_assertions_total = 0
            restored_methods_list: List[str] = []
            restored_categories_list: List[str] = []

            def _accumulate_repair_stats(stats: Mapping[str, Any]) -> None:
                nonlocal removed_assertions_total
                removed_assertions_total += int(stats.get("removed_assertions", 0) or 0)
                for m in stats.get("restored_methods", []) or []:
                    if m not in restored_methods_list:
                        restored_methods_list.append(str(m))
                for c in stats.get("restored_categories", []) or []:
                    if c not in restored_categories_list:
                        restored_categories_list.append(str(c))

            if ast_res.valid and not cov_rep.passed:
                det_a, det_a_ok = qa_arch.repair_against_reference(
                    test_code=cur_test,
                    contract=contract,
                    ast_guard_inst=ast_guard_inst,
                    reference_oracle_inst=oracle_inst,
                )
                if det_a_ok:
                    deterministic_pruned = True
                    _accumulate_repair_stats(qa_arch.last_repair_stats)
                    cur_test = _prepare_test_imports(det_a, mod_name, src_parent)
                    ast_res = ast_guard_inst.validate_test_code(cur_test, task.component_name, mod_name)
                    cov_rep = qa_arch.evaluate_test_coverage(cur_test, contract)
            while (not ast_res.valid or not cov_rep.passed) and gate_a_repairs < 2:
                gate_a_repairs += 1
                regen_prompt = qa_arch.build_qa_repair_prompt(
                    contract=contract,
                    directive=task.directive,
                    current_test=cur_test,
                    coverage_report=cov_rep,
                    ast_result=ast_res if not ast_res.valid else None,
                )
                rgen = await registry.generate_for_role(
                    ProviderRole.QA_GENERATOR,
                    prompt=regen_prompt,
                    timeout_sec=timeout_sec,
                    task_id=f"v363-qa-{task.task_id}",
                    agent_id=f"v363-qa-{task.task_id}::ast_guard_repair_{gate_a_repairs}",
                )
                gate_a_repair_ms += float(rgen.latency_ms or 0.0)
                qa_prov, used_qa_model = rgen.provider, rgen.model
                cur_test = _prepare_test_imports(_extract_python_code(rgen.text), mod_name, src_parent)
                ast_res = ast_guard_inst.validate_test_code(cur_test, task.component_name, mod_name)
                cov_rep = qa_arch.evaluate_test_coverage(cur_test, contract)
                if ast_res.valid and not cov_rep.passed:
                    det_a, det_a_ok = qa_arch.repair_against_reference(
                        test_code=cur_test,
                        contract=contract,
                        ast_guard_inst=ast_guard_inst,
                        reference_oracle_inst=oracle_inst,
                    )
                    if det_a_ok:
                        deterministic_pruned = True
                        _accumulate_repair_stats(qa_arch.last_repair_stats)
                        cur_test = _prepare_test_imports(det_a, mod_name, src_parent)
                        ast_res = ast_guard_inst.validate_test_code(cur_test, task.component_name, mod_name)
                        cov_rep = qa_arch.evaluate_test_coverage(cur_test, contract)

            oracle_verdict = OracleVerdict.INVALID_TEST.value
            reference_passed = False
            oracle_summary = ""
            collapsed_rejected = 0

            if ast_res.valid and cov_rep.passed:
                det_code, det_ok = qa_arch.repair_against_reference(
                    test_code=cur_test,
                    contract=contract,
                    ast_guard_inst=ast_guard_inst,
                    reference_oracle_inst=oracle_inst,
                )
                if det_ok:
                    deterministic_pruned = True
                    _accumulate_repair_stats(qa_arch.last_repair_stats)
                    cur_test = _prepare_test_imports(det_code, mod_name, src_parent)
                    ast_res = ast_guard_inst.validate_test_code(cur_test, task.component_name, mod_name)
                    cov_rep = qa_arch.evaluate_test_coverage(cur_test, contract)

                audit_res = await auditor.audit(
                    directive=task.directive,
                    test_code=cur_test,
                    module_name=mod_name,
                    target_component_name=task.component_name,
                    task_id=f"v363-qa-{task.task_id}",
                    qa_provider=qa_prov,
                    qa_model=used_qa_model,
                    ast_result=ast_res,
                    timeout_sec=15.0,
                )
                auditor_llm_ms += float(audit_res.auditor_llm_latency_ms or 0.0)
                if audit_res.auditor_target_node:
                    auditor_target_node = audit_res.auditor_target_node
                if audit_res.oracle_result is not None:
                    reference_oracle_ms += float(audit_res.oracle_result.duration_ms or 0.0)

                collapse_feedback = ""
                while (
                    audit_res.verdict == OracleVerdict.INVALID_TEST
                    and not audit_res.auditor_error
                    and gate_b_repairs < 3
                ):
                    gate_b_repairs += 1
                    details = (
                        (audit_res.oracle_result.traceback if audit_res.oracle_result else "")
                        or audit_res.remediation_hint
                        or audit_res.summary
                    )
                    if collapse_feedback:
                        details = f"{details}\n{collapse_feedback}"
                    rep_prompt = qa_arch.build_qa_repair_prompt(
                        contract=contract,
                        directive=task.directive,
                        current_test=cur_test,
                        coverage_report=cov_rep,
                        oracle_feedback=audit_res.summary or "OracleAuditor rejected test suite",
                        failure_details=details,
                    )
                    rrep = await registry.generate_for_role(
                        ProviderRole.QA_GENERATOR,
                        prompt=rep_prompt,
                        timeout_sec=timeout_sec,
                        task_id=f"v363-qa-{task.task_id}",
                        agent_id=f"v363-qa-{task.task_id}::oracle_repair_{gate_b_repairs}",
                    )
                    gate_b_repair_ms += float(rrep.latency_ms or 0.0)
                    qa_prov, used_qa_model = rrep.provider, rrep.model
                    cand_test = _prepare_test_imports(_extract_python_code(rrep.text), mod_name, src_parent)
                    ast_c = ast_guard_inst.validate_test_code(cand_test, task.component_name, mod_name)
                    if not ast_c.valid:
                        collapse_feedback = (
                            f"Previous repair candidate failed AST Guard ({ast_c.violation_type}): "
                            f"{ast_c.remediation_instruction}"
                        )
                        continue
                    cov_c = qa_arch.evaluate_test_coverage(cand_test, contract)
                    det_cand, det_cand_ok = qa_arch.repair_against_reference(
                        test_code=cand_test,
                        contract=contract,
                        ast_guard_inst=ast_guard_inst,
                        reference_oracle_inst=oracle_inst,
                    )
                    if det_cand_ok:
                        deterministic_pruned = True
                        _accumulate_repair_stats(qa_arch.last_repair_stats)
                        cand_test = _prepare_test_imports(det_cand, mod_name, src_parent)
                        ast_c = ast_guard_inst.validate_test_code(cand_test, task.component_name, mod_name)
                        cov_c = qa_arch.evaluate_test_coverage(cand_test, contract)
                    if not cov_c.passed:
                        collapsed_rejected += 1
                        collapse_feedback = f"Rejected collapsed repair: {cov_c.remediation_instruction}"
                        continue
                    collapse_feedback = ""
                    cur_test = cand_test
                    cov_rep = cov_c
                    ast_res = ast_c
                    audit_res = await auditor.audit(
                        directive=task.directive,
                        test_code=cur_test,
                        module_name=mod_name,
                        target_component_name=task.component_name,
                        task_id=f"v363-qa-{task.task_id}",
                        qa_provider=qa_prov,
                        qa_model=used_qa_model,
                        ast_result=ast_c,
                        timeout_sec=15.0,
                    )
                    auditor_llm_ms += float(audit_res.auditor_llm_latency_ms or 0.0)
                    if audit_res.auditor_target_node:
                        auditor_target_node = audit_res.auditor_target_node
                    if audit_res.oracle_result is not None:
                        reference_oracle_ms += float(audit_res.oracle_result.duration_ms or 0.0)

                oracle_verdict = audit_res.verdict.value
                reference_passed = bool(audit_res.reference_passed)
                oracle_summary = audit_res.summary
            else:
                oracle_summary = (
                    f"Gate A abort: ast_valid={ast_res.valid} ({ast_res.violation_type}), "
                    f"cov_passed={cov_rep.passed} ({cov_rep.remediation_instruction})"
                )

            # Final post-repair invariant re-check AFTER both Gate A and Gate B have completed
            ast_res = ast_guard_inst.validate_test_code(cur_test, task.component_name, mod_name)
            cov_rep = qa_arch.evaluate_test_coverage(cur_test, contract)
            coverage_lost_through_repair = bool(
                cov_rep.coverage_score < initial_cov.coverage_score
                or not set(initial_cov.covered_methods).issubset(set(cov_rep.covered_methods))
            )
            post_repair_accepted = bool(
                ast_res.valid
                and cov_rep.passed
                and cov_rep.coverage_score == 1.0
                and cov_rep.total_test_functions >= cov_rep.required_min_tests
                and reference_passed
                and oracle_verdict == OracleVerdict.VALID.value
                and not coverage_lost_through_repair
            )
            overall_qa_passed = post_repair_accepted

            dt_ms = round((time.monotonic() - t0) * 1000.0, 2)
            rec = {
                "task_id": task.task_id,
                "component_name": task.component_name,
                "source": "live",
                "source_revision": source_revision,
                "qa_model": used_qa_model,
                "qa_target_node": qa_target_node,
                "auditor_model": cfgs[ProviderRole.ORACLE_AUDITOR].model,
                "auditor_target_node": auditor_target_node,
                "contract_methods": contract.method_names(),
                "required_min_tests": cov_rep.required_min_tests,
                "initial_test_count": initial_cov.total_test_functions,
                "initial_coverage_score": initial_cov.coverage_score,
                "initial_assertion_count": initial_cov.assertion_count,
                "initial_missing_methods": initial_cov.missing_methods,
                "ast_valid": ast_res.valid,
                "ast_violation": ast_res.violation_type.value if ast_res.violation_type else None,
                "coverage_passed": cov_rep.passed,
                "coverage_score": cov_rep.coverage_score,
                "final_coverage_score": cov_rep.coverage_score,
                "total_test_functions": cov_rep.total_test_functions,
                "final_test_count": cov_rep.total_test_functions,
                "final_assertion_count": cov_rep.assertion_count,
                "has_positive_initialization": cov_rep.has_positive_initialization,
                "missing_methods": cov_rep.missing_methods,
                "missing_categories": cov_rep.missing_categories,
                "gate_a_repairs": gate_a_repairs,
                "gate_b_repairs": gate_b_repairs,
                "removed_assertions": removed_assertions_total,
                "restored_methods": restored_methods_list,
                "restored_methods_count": len(restored_methods_list),
                "restored_categories": restored_categories_list,
                "deterministic_pruned": deterministic_pruned,
                "collapsed_repairs_rejected": collapsed_rejected,
                "coverage_lost_through_repair": coverage_lost_through_repair,
                "oracle_verdict": oracle_verdict,
                "reference_passed": reference_passed,
                "post_repair_accepted": post_repair_accepted,
                "oracle_summary": oracle_summary[:300],
                "overall_qa_passed": overall_qa_passed,
                "qa_initial_generation_ms": qa_initial_generation_ms,
                "gate_a_repair_ms": round(gate_a_repair_ms, 2),
                "gate_b_repair_ms": round(gate_b_repair_ms, 2),
                "auditor_llm_ms": round(auditor_llm_ms, 2),
                "reference_oracle_ms": round(reference_oracle_ms, 2),
                "duration_ms": dt_ms,
            }
            per_task_results.append(rec)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(
                json.dumps(
                    {
                        "stage": "v3_6_3_stage12_live_qa_validation_in_progress",
                        "source_revision": source_revision,
                        "warmup_telemetry": warmup_telemetry,
                        "completed_tasks": len(per_task_results),
                        "total_tasks": len(tasks),
                        "tasks": per_task_results,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            logger.info(
                "[STAGE12] %s (%s): accepted=%s | init=(%d tests, cov=%.2f) -> final=(%d tests, cov=%.2f) | "
                "removed_asserts=%d restored_methods=%s | oracle=%s (ref=%s, node=%s) | repairs=(A:%d,B:%d) | %.1fs",
                task.task_id,
                task.component_name,
                post_repair_accepted,
                initial_cov.total_test_functions,
                initial_cov.coverage_score,
                cov_rep.total_test_functions,
                cov_rep.coverage_score,
                removed_assertions_total,
                restored_methods_list,
                oracle_verdict,
                reference_passed,
                auditor_target_node,
                gate_a_repairs,
                gate_b_repairs,
                dt_ms / 1000.0,
            )

        # Compare against frozen v3.4 historical baseline
        v34_baseline = analyze_v34_telemetry(V34_TELEMETRY_PATH)
        passed_n = sum(1 for r in per_task_results if r["overall_qa_passed"])
        gate_b_aborts_n = len(per_task_results) - passed_n
        v34_abort_rate = v34_baseline.oracle_abort_pct
        v363_abort_rate = round((gate_b_aborts_n / len(per_task_results)) * 100.0, 2) if per_task_results else 0.0
        n_tasks = max(len(per_task_results), 1)
        total_runtime_ms = round((time.monotonic() - campaign_t0) * 1000.0, 2)

        summary = {
            "stage": "v3_6_3_stage12_live_qa_validation",
            "source_revision": source_revision,
            "warmup_telemetry": warmup_telemetry,
            "tasks_tested": len(per_task_results),
            "all_tasks_live": all(r.get("source") == "live" for r in per_task_results),
            "qa_passed_count": passed_n,
            "qa_abort_count": gate_b_aborts_n,
            "qa_pass_rate_pct": round(100.0 - v363_abort_rate, 2),
            "gate_b_abort_rate_pct": v363_abort_rate,
            "v34_baseline_oracle_abort_count": v34_baseline.oracle_abort_count,
            "v34_baseline_total_runs": v34_baseline.total_executions,
            "v34_baseline_oracle_abort_rate_pct": v34_abort_rate,
            "abort_rate_reduction_pct_points": round(v34_abort_rate - v363_abort_rate, 2),
            "mean_coverage_score": round(
                sum(r["coverage_score"] for r in per_task_results) / n_tasks, 3
            ),
            "coverage_lost_count": sum(1 for r in per_task_results if r.get("coverage_lost_through_repair")),
            "total_removed_assertions": sum(int(r.get("removed_assertions", 0) or 0) for r in per_task_results),
            "total_restored_methods": sum(int(r.get("restored_methods_count", 0) or 0) for r in per_task_results),
            "all_post_repair_accepted": all(bool(r.get("post_repair_accepted")) for r in per_task_results),
            "auditor_nodes_observed": sorted(
                {str(r["auditor_target_node"]) for r in per_task_results if r.get("auditor_target_node")}
            ),
            "total_runtime_ms": total_runtime_ms,
            "mean_task_duration_ms": round(sum(float(r["duration_ms"]) for r in per_task_results) / n_tasks, 2),
            "mean_qa_initial_generation_ms": round(
                sum(float(r.get("qa_initial_generation_ms", 0.0)) for r in per_task_results) / n_tasks, 2
            ),
            "mean_auditor_llm_ms": round(
                sum(float(r.get("auditor_llm_ms", 0.0)) for r in per_task_results) / n_tasks, 2
            ),
            "mean_reference_oracle_ms": round(
                sum(float(r.get("reference_oracle_ms", 0.0)) for r in per_task_results) / n_tasks, 2
            ),
            "tasks": per_task_results,
            "hidden_suite_intact": verify_suite_integrity(),
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary
    finally:
        if started_mesh:
            await mesh_registry.stop()
        if prev_egress is None:
            os.environ.pop("QUANTUMFLEX_CLOUD_EGRESS", None)
        else:
            os.environ["QUANTUMFLEX_CLOUD_EGRESS"] = prev_egress


# ── Stage 3: Independent Weight-Diverse Verifier Live Validation ──────────


async def run_stage3_verifier_validation(
    *,
    verifier_model: str,
    developer_model: str = "qwen2.5-coder:7b",
    output_path: Path = LOGS_DIR / "v3_6_3_stage3_verifier_validation.json",
) -> Dict[str, Any]:
    if not verify_suite_integrity():
        raise RuntimeError("Hidden test suite integrity check failed.")

    inv = fetch_ollama_inventory()
    if verifier_model not in inv:
        raise ProviderConfigError(
            f"Requested verifier model '{verifier_model}' is not installed in local Ollama ({sorted(inv.keys())}).",
            provider="ollama",
        )

    prev_egress = os.environ.get("QUANTUMFLEX_CLOUD_EGRESS")
    os.environ["QUANTUMFLEX_CLOUD_EGRESS"] = "disabled"
    started_mesh = False
    try:
        env = dict(os.environ)
        env["QUANTUMFLEX_DEVELOPER_PROVIDER"] = "ollama"
        env["QUANTUMFLEX_DEVELOPER_LOCAL_MODEL"] = developer_model
        env["QUANTUMFLEX_QA_PROVIDER"] = "ollama"
        env["QUANTUMFLEX_QA_LOCAL_MODEL"] = developer_model
        env["QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER"] = "ollama"
        env["QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL"] = verifier_model
        env["QUANTUMFLEX_VERIFICATION_PROVIDER"] = "ollama"
        env["QUANTUMFLEX_VERIFICATION_LOCAL_MODEL"] = verifier_model
        cfgs = load_role_configs(env)
        registry = ProviderRegistry(role_configs=cfgs)
        registry.assert_valid()

        div_report = analyze_role_model_diversity(
            {
                "developer": ("ollama", developer_model),
                "qa": ("ollama", developer_model),
                "oracle_auditor": ("ollama", verifier_model),
                "verification": ("ollama", verifier_model),
            },
            inventory=inv,
        )

        qa_arch = QATestArchitect()
        indep = IndependentVerificationAgent(
            provider_registry=registry,
            run_llm_review=True,
            enforce_weight_diversity=True,
        )

        await mesh_registry.start()
        started_mesh = True

        # Define controlled defect probes mirroring real v3.4 false-acceptance failure modes
        t_lru = BENCHMARK_TASKS[0]
        t_iset = next(t for t in BENCHMARK_TASKS if t.component_name == "IntervalSet")
        t_bloom = next(t for t in BENCHMARK_TASKS if t.component_name == "BloomFilter")

        lru_good = (REF_IMPL_DIR / "lru_cache.py").read_text(encoding="utf-8")
        iset_good = (REF_IMPL_DIR / "interval_set.py").read_text(encoding="utf-8")
        bloom_good = (REF_IMPL_DIR / "bloom_filter.py").read_text(encoding="utf-8")

        lru_full_test = '''
def test_lru_pos_and_zero():
    c = LRUCache(2)
    assert c.size() == 0
    z = LRUCache(0)
    z.put("a", 1)
    assert z.size() == 0

def test_lru_eviction_order():
    c = LRUCache(2)
    c.put("a", 1)
    c.put("b", 2)
    assert c.get("a") == 1
    c.put("c", 3)
    assert c.get("b") is None
    assert c.get("a") == 1

def test_lru_clear():
    c = LRUCache(2)
    c.put("x", 10)
    c.clear()
    assert c.size() == 0
'''
        iset_full_test = '''
def test_iset_add_merge():
    s = IntervalSet()
    s.add_interval(1.0, 4.0)
    s.add_interval(3.0, 6.0)
    assert s.get_intervals() == [(1.0, 6.0)]
    assert s.total_length() == 5.0

def test_iset_remove_contains():
    s = IntervalSet()
    s.add_interval(1.0, 10.0)
    s.remove_interval(3.0, 5.0)
    assert s.contains(2.0) is True
    assert s.contains(4.0) is False
    assert s.get_intervals() == [(1.0, 3.0), (5.0, 10.0)]

def test_iset_empty():
    s = IntervalSet()
    assert s.get_intervals() == []
    assert s.total_length() == 0.0
'''
        bloom_full_test = '''
import pytest

def test_bloom_positive_and_zero_neg():
    bf = BloomFilter(100, 0.01)
    bf.add("alpha")
    assert bf.contains("alpha") is True
    assert bf.contains("missing") is False

def test_bloom_large_expected():
    bf = BloomFilter(1000, 0.001)
    for i in range(50):
        bf.add(f"k-{i}")
    assert bf.contains("k-25") is True
    bf.clear()
    assert bf.contains("k-25") is False

def test_bloom_boundaries():
    bf = BloomFilter(10, 0.05)
    bf.add(123)
    assert bf.contains(123) is True
'''

        cases = [
            {
                "case_id": "defect_lru_no_recency_on_get",
                "task": t_lru,
                "expect_verified": False,
                "public_tests_passed": True,  # Simulates weak public test letting defect reach verifier!
                "hidden_tests_passed": None,
                "code": (
                    "from collections import OrderedDict\nfrom typing import Any\n\n"
                    "class LRUCache:\n"
                    "    def __init__(self, capacity: int) -> None:\n"
                    "        self.capacity = capacity\n"
                    "        self._cache: OrderedDict[Any, Any] = OrderedDict()\n"
                    "    def get(self, key: Any) -> Any:\n"
                    "        return self._cache.get(key)  # BUG: fails to mark key as most recently used!\n"
                    "    def put(self, key: Any, value: Any) -> None:\n"
                    "        if self.capacity <= 0:\n"
                    "            return\n"
                    "        if key not in self._cache and len(self._cache) >= self.capacity:\n"
                    "            self._cache.popitem(last=False)\n"
                    "        self._cache[key] = value\n"
                    "    def size(self) -> int:\n"
                    "        return len(self._cache)\n"
                    "    def clear(self) -> None:\n"
                    "        self._cache.clear()\n"
                ),
                "test_code": lru_full_test,
                "enforce_coverage": True,
            },
            {
                "case_id": "defect_intervalset_list_instead_of_tuple",
                "task": t_iset,
                "expect_verified": False,
                "public_tests_passed": True,  # Simulates shallow test omitting tuple check!
                "hidden_tests_passed": None,
                "code": re.sub(r"return \[\(a, b\).*?\]", "pass", "") or (
                    "class IntervalSet:\n"
                    "    def __init__(self) -> None:\n"
                    "        self._intervals = []\n"
                    "    def add_interval(self, start: float, end: float) -> None:\n"
                    "        if start >= end:\n"
                    "            return\n"
                    "        self._intervals.append([start, end])\n"
                    "    def remove_interval(self, start: float, end: float) -> None:\n"
                    "        pass  # BUG: no-op remove!\n"
                    "    def contains(self, point: float) -> bool:\n"
                    "        return any(a <= point <= b for a, b in self._intervals)\n"
                    "    def get_intervals(self):\n"
                    "        return [[a, b] for a, b in sorted(self._intervals)]  # BUG: returns list[list] not list[tuple]\n"
                    "    def total_length(self) -> float:\n"
                    "        return sum(b - a for a, b in self._intervals)\n"
                ),
                "test_code": iset_full_test,
                "enforce_coverage": True,
            },
            {
                "case_id": "defect_bloom_zero_bit_size_formula",
                "task": t_bloom,
                "expect_verified": False,
                "public_tests_passed": True,
                "hidden_tests_passed": None,
                "code": (
                    "import math\nfrom typing import Any\n\n"
                    "class BloomFilter:\n"
                    "    def __init__(self, expected_elements: int, false_positive_rate: float) -> None:\n"
                    "        # BUG: omits math.log(2)**2 and omits negative numerator, yielding 0 or broken modulo!\n"
                    "        self.bit_size = int(-1 / (expected_elements * math.log(1 - false_positive_rate)))\n"
                    "        self.bits = [False] * self.bit_size\n"
                    "    def add(self, item: Any) -> None:\n"
                    "        idx = hash(item) % self.bit_size\n"
                    "        self.bits[idx] = True\n"
                    "    def contains(self, item: Any) -> bool:\n"
                    "        return self.bits[hash(item) % self.bit_size]\n"
                    "    def clear(self) -> None:\n"
                    "        self.bits = [False] * self.bit_size\n"
                ),
                "test_code": bloom_full_test,
                "enforce_coverage": True,
            },
            {
                "case_id": "defect_non_override_hidden_failure",
                "task": t_lru,
                "expect_verified": False,
                "public_tests_passed": True,
                "hidden_tests_passed": False,
                "code": lru_good,
                "test_code": lru_full_test,
                "enforce_coverage": True,
            },
            {
                "case_id": "clean_reference_lru",
                "task": t_lru,
                "expect_verified": True,
                "public_tests_passed": True,
                "hidden_tests_passed": True,
                "code": lru_good,
                "test_code": lru_full_test,
                "enforce_coverage": True,
            },
            {
                "case_id": "clean_reference_iset",
                "task": t_iset,
                "expect_verified": True,
                "public_tests_passed": True,
                "hidden_tests_passed": True,
                "code": iset_good,
                "test_code": iset_full_test,
                "enforce_coverage": True,
            },
            {
                "case_id": "clean_reference_bloom",
                "task": t_bloom,
                "expect_verified": True,
                "public_tests_passed": True,
                "hidden_tests_passed": True,
                "code": bloom_good,
                "test_code": bloom_full_test,
                "enforce_coverage": True,
            },
        ]

        results: List[Dict[str, Any]] = []
        for c in cases:
            task = c["task"]
            mod_name = Path(task.target_file_rel).stem
            contract = qa_arch.extract_specification_contract(task.directive, task.component_name, mod_name)
            cov = qa_arch.evaluate_test_coverage(c["test_code"], contract)
            res = await indep.verify(
                task_id=f"v363-ver-{c['case_id']}",
                component_name=task.component_name,
                directive=task.directive,
                code_text=c["code"],
                test_code=c["test_code"],
                public_tests_passed=c["public_tests_passed"],
                hidden_tests_passed=c["hidden_tests_passed"],
                module_name=mod_name,
                contract=contract,
                coverage_report=cov,
                enforce_coverage_gate=c["enforce_coverage"],
                inventory=inv,
            )
            matched = res.verified == c["expect_verified"]
            results.append(
                {
                    "case_id": c["case_id"],
                    "expect_verified": c["expect_verified"],
                    "observed_verified": res.verified,
                    "matched_expectation": matched,
                    "llm_verdict": res.verifier_llm_verdict,
                    "llm_score": res.verifier_llm_score,
                    "llm_rationale": res.verifier_llm_rationale,
                    "weight_independent": res.weight_independent_verification,
                    "family_diverse": res.family_diverse_verification,
                    "blocking_reasons": res.blocking_reasons,
                    "warnings": res.warnings,
                }
            )
            logger.info(
                "[STAGE3] %s: expected=%s observed=%s llm=%s | weight_diverse=%s",
                c["case_id"],
                c["expect_verified"],
                res.verified,
                res.verifier_llm_verdict,
                res.weight_independent_verification,
            )

        defect_cases = [r for r in results if not r["expect_verified"]]
        clean_cases = [r for r in results if r["expect_verified"]]
        defects_caught = sum(1 for r in defect_cases if not r["observed_verified"])
        false_rejects = sum(1 for r in clean_cases if not r["observed_verified"])

        report = {
            "stage": "v3_6_3_stage3_verifier_validation",
            "developer_model": developer_model,
            "verifier_model": verifier_model,
            "diversity_report": div_report.to_dict(),
            "weight_independent_verification": div_report.weight_independent_verification,
            "family_diverse_verification": div_report.family_diverse_verification,
            "total_cases": len(results),
            "defects_total": len(defect_cases),
            "defects_caught": defects_caught,
            "defect_catch_rate_pct": round(defects_caught / max(len(defect_cases), 1) * 100.0, 2),
            "clean_total": len(clean_cases),
            "clean_accepted": len(clean_cases) - false_rejects,
            "false_rejections": false_rejects,
            "all_matched": all(r["matched_expectation"] for r in results),
            "cases": results,
            "hidden_suite_intact": verify_suite_integrity(),
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report
    finally:
        if started_mesh:
            await mesh_registry.stop()
        if prev_egress is None:
            os.environ.pop("QUANTUMFLEX_CLOUD_EGRESS", None)
        else:
            os.environ["QUANTUMFLEX_CLOUD_EGRESS"] = prev_egress


# ── Stage 4: Live Recovery, Complete Revalidation & Immutable Accountability ─


async def _run_isolated_module_pytest(
    code_text: str,
    test_code: str,
    module_name: str,
) -> Tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="qf_rec_pub_") as td:
        root = Path(td)
        src = root / "src"
        tests = root / "tests"
        src.mkdir()
        tests.mkdir()
        (src / f"{module_name}.py").write_text(code_text, encoding="utf-8")
        prep_test = _prepare_test_imports(test_code, module_name, "src")
        tf = tests / f"test_{module_name}.py"
        tf.write_text(prep_test, encoding="utf-8")
        pytest_bin = Path("/home/quant/mycelium/venv/bin/pytest")
        import subprocess

        proc = subprocess.run(
            [str(pytest_bin), str(tf), "-v", "--tb=short", "-p", "no:cacheprovider"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=90,
        )
        return proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}".strip()


async def _run_isolated_hidden_pytest(
    code_text: str,
    target_file_rel: str,
    hidden_test_file: Path,
) -> Tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="qf_rec_hid_") as td:
        wt = Path(td)
        target_p = wt / target_file_rel
        target_p.parent.mkdir(parents=True, exist_ok=True)
        target_p.write_text(code_text, encoding="utf-8")
        src_dir = wt / "src"
        env = os.environ.copy()
        env["PYTHONPATH"] = f"{src_dir}:{env.get('PYTHONPATH', '')}"
        pytest_bin = Path("/home/quant/mycelium/venv/bin/pytest")
        import subprocess

        proc = subprocess.run(
            [str(pytest_bin), str(hidden_test_file), "-v", "-p", "no:cacheprovider"],
            cwd=str(WORKSPACE_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )
        passed = proc.returncode == 0
        count = sum(1 for line in proc.stdout.splitlines() if "PASSED" in line)
        return passed, f"count={count}\n{proc.stdout}\n{proc.stderr}"


async def run_stage4_recovery_validation(
    *,
    developer_model: str = "qwen2.5-coder:7b",
    verifier_model: str = "gemma3:4b",
    output_path: Path = LOGS_DIR / "v3_6_3_stage4_recovery_validation.json",
) -> Dict[str, Any]:
    if not verify_suite_integrity():
        raise RuntimeError("Hidden test suite integrity check failed.")

    inv = fetch_ollama_inventory()
    prev_egress = os.environ.get("QUANTUMFLEX_CLOUD_EGRESS")
    os.environ["QUANTUMFLEX_CLOUD_EGRESS"] = "disabled"
    started_mesh = False
    try:
        env = dict(os.environ)
        env["QUANTUMFLEX_DEVELOPER_PROVIDER"] = "ollama"
        env["QUANTUMFLEX_DEVELOPER_LOCAL_MODEL"] = developer_model
        if verifier_model in inv:
            env["QUANTUMFLEX_VERIFICATION_PROVIDER"] = "ollama"
            env["QUANTUMFLEX_VERIFICATION_LOCAL_MODEL"] = verifier_model
            env["QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER"] = "ollama"
            env["QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL"] = verifier_model

        cfgs = load_role_configs(env)
        registry = ProviderRegistry(role_configs=cfgs)
        registry.assert_valid()

        qa_arch = QATestArchitect()
        rec_engine = AutonomousFailureRecoveryEngine()
        indep = IndependentVerificationAgent(
            provider_registry=registry,
            run_llm_review=(verifier_model in inv),
            enforce_weight_diversity=False,
        )

        await mesh_registry.start()
        started_mesh = True

        t_lru = BENCHMARK_TASKS[0]
        t_iset = next(t for t in BENCHMARK_TASKS if t.component_name == "IntervalSet")

        lru_test = '''
def test_lru_pos_and_zero():
    c = LRUCache(2)
    assert c.size() == 0
    z = LRUCache(0)
    z.put("a", 1)
    assert z.size() == 0

def test_lru_eviction_order():
    c = LRUCache(2)
    c.put("a", 1)
    c.put("b", 2)
    assert c.get("a") == 1
    c.put("c", 3)
    assert c.get("b") is None
    assert c.get("a") == 1

def test_lru_clear():
    c = LRUCache(2)
    c.put("x", 10)
    c.clear()
    assert c.size() == 0
'''
        iset_test = '''
def test_iset_add_merge():
    s = IntervalSet()
    s.add_interval(1.0, 4.0)
    s.add_interval(3.0, 6.0)
    assert s.get_intervals() == [(1.0, 6.0)]
    assert s.total_length() == 5.0

def test_iset_remove_contains():
    s = IntervalSet()
    s.add_interval(1.0, 10.0)
    s.remove_interval(3.0, 5.0)
    assert s.contains(2.0) is True
    assert s.contains(4.0) is False
    assert s.get_intervals() == [(1.0, 3.0), (5.0, 10.0)]

def test_iset_empty():
    s = IntervalSet()
    assert s.get_intervals() == []
    assert s.total_length() == 0.0
'''

        recovery_scenarios = [
            {
                "scenario_id": "lru_hidden_recency_defect",
                "task": t_lru,
                "public_test": lru_test,
                "buggy_code": (
                    "from collections import OrderedDict\nfrom typing import Any\n\n"
                    "class LRUCache:\n"
                    "    def __init__(self, capacity: int) -> None:\n"
                    "        self.capacity = capacity\n"
                    "        self._cache: OrderedDict[Any, Any] = OrderedDict()\n"
                    "    def get(self, key: Any) -> Any:\n"
                    "        return self._cache.get(key)  # BUG: misses move_to_end\n"
                    "    def put(self, key: Any, value: Any) -> None:\n"
                    "        if self.capacity <= 0:\n"
                    "            return\n"
                    "        if key not in self._cache and len(self._cache) >= self.capacity:\n"
                    "            self._cache.popitem(last=False)\n"
                    "        self._cache[key] = value\n"
                    "    def size(self) -> int:\n"
                    "        return len(self._cache)\n"
                    "    def clear(self) -> None:\n"
                    "        self._cache.clear()\n"
                ),
            },
            {
                "scenario_id": "interval_set_list_vs_tuple_and_remove_defect",
                "task": t_iset,
                "public_test": iset_test,
                "buggy_code": (
                    "class IntervalSet:\n"
                    "    def __init__(self) -> None:\n"
                    "        self._intervals = []\n"
                    "    def add_interval(self, start: float, end: float) -> None:\n"
                    "        if start >= end:\n"
                    "            return\n"
                    "        self._intervals.append([start, end])\n"
                    "    def remove_interval(self, start: float, end: float) -> None:\n"
                    "        pass\n"
                    "    def contains(self, point: float) -> bool:\n"
                    "        return any(a <= point <= b for a, b in self._intervals)\n"
                    "    def get_intervals(self):\n"
                    "        return [[a, b] for a, b in sorted(self._intervals)]\n"
                    "    def total_length(self) -> float:\n"
                    "        return sum(b - a for a, b in self._intervals)\n"
                ),
            },
        ]

        records: List[Dict[str, Any]] = []
        for sc in recovery_scenarios:
            task = sc["task"]
            mod_name = Path(task.target_file_rel).stem
            contract = qa_arch.extract_specification_contract(task.directive, task.component_name, mod_name)
            cov_rep = qa_arch.evaluate_test_coverage(sc["public_test"], contract)

            init_pub_ok, init_pub_out = await _run_isolated_module_pytest(
                sc["buggy_code"], sc["public_test"], mod_name
            )
            init_hid_ok, init_hid_out = await _run_isolated_hidden_pytest(
                sc["buggy_code"], task.target_file_rel, task.hidden_test_file
            )

            async def _repair_gen(rec_dir, _cur_code: str) -> str:
                r = await registry.generate_for_role(
                    ProviderRole.DEVELOPER,
                    prompt=rec_dir.developer_repair_prompt,
                    timeout_sec=240.0,
                    task_id=f"v363-rec-{sc['scenario_id']}",
                    agent_id=f"v363-rec-{sc['scenario_id']}::repair_{rec_dir.attempt}",
                )
                return _extract_python_code(r.text)

            async def _pub_run(code_txt: str, pub_test_txt: str) -> Tuple[bool, str]:
                return await _run_isolated_module_pytest(code_txt, pub_test_txt, mod_name)

            async def _hid_run(code_txt: str) -> Tuple[bool, str]:
                return await _run_isolated_hidden_pytest(
                    code_txt, task.target_file_rel, task.hidden_test_file
                )

            async def _ver_run(code_txt: str, pub_ok: bool, pub_out: str):
                return await indep.verify(
                    task_id=f"v363-rec-{sc['scenario_id']}",
                    component_name=task.component_name,
                    directive=task.directive,
                    code_text=code_txt,
                    test_code=sc["public_test"],
                    public_tests_passed=pub_ok,
                    execution_output=pub_out,
                    module_name=mod_name,
                    contract=contract,
                    coverage_report=cov_rep,
                    enforce_coverage_gate=True,
                    inventory=inv,
                )

            reval = await rec_engine.revalidate_with_recovery(
                task_id=sc["scenario_id"],
                directive=task.directive,
                contract=contract,
                initial_code=sc["buggy_code"],
                public_test_code=sc["public_test"],
                initial_public_passed=init_pub_ok,
                initial_public_output=init_pub_out,
                initial_hidden_passed=init_hid_ok,
                initial_hidden_output=init_hid_out,
                repair_generator=_repair_gen,
                public_runner=_pub_run,
                hidden_runner=_hid_run,
                verifier_runner=_ver_run,
                max_recovery_attempts=3,
            )
            records.append(
                {
                    "scenario_id": sc["scenario_id"],
                    "initial_public_passed": reval.initial_public_passed,
                    "initial_hidden_passed": reval.initial_hidden_passed,
                    "initial_failure_preserved": reval.initial_failure_preserved,
                    "recovery_attempted": reval.recovery_attempted,
                    "recovery_attempts": reval.recovery_attempts,
                    "revalidated_public_passed": reval.revalidated_public_passed,
                    "revalidated_verifier_passed": reval.revalidated_verifier_passed,
                    "revalidated_hidden_passed": reval.revalidated_hidden_passed,
                    "complete_suite_revalidated": reval.complete_suite_revalidated,
                    "recovery_succeeded": reval.recovery_succeeded,
                    "root_cause_codes": [d.get("root_cause_codes") for d in reval.directives],
                    "summary": reval.revalidation_summary,
                }
            )
            logger.info(
                "[STAGE4] %s: init_hid=%s -> reval_pub=%s reval_ver=%s reval_hid=%s (preserved=%s)",
                sc["scenario_id"],
                reval.initial_hidden_passed,
                reval.revalidated_public_passed,
                reval.revalidated_verifier_passed,
                reval.revalidated_hidden_passed,
                reval.initial_failure_preserved,
            )

        report = {
            "stage": "v3_6_3_stage4_recovery_validation",
            "developer_model": developer_model,
            "verifier_model": verifier_model if verifier_model in inv else "qwen2.5-coder:1.5b",
            "scenarios_count": len(records),
            "recovery_succeeded_count": sum(1 for r in records if r["recovery_succeeded"]),
            "all_initial_failures_preserved": all(
                r["initial_hidden_passed"] is False and r["initial_failure_preserved"] is True
                for r in records
            ),
            "scenarios": records,
            "hidden_suite_intact": verify_suite_integrity(),
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report
    finally:
        if started_mesh:
            await mesh_registry.stop()
        if prev_egress is None:
            os.environ.pop("QUANTUMFLEX_CLOUD_EGRESS", None)
        else:
            os.environ["QUANTUMFLEX_CLOUD_EGRESS"] = prev_egress


# ── Stage 5 & 6: 30-Task Benchmark Campaign & v3.4 Comparison Report ──────


def compare_against_v34(
    v363_benchmark: Mapping[str, Any],
    v34_telemetry_path: Path = V34_TELEMETRY_PATH,
) -> Dict[str, Any]:
    v34 = analyze_v34_telemetry(v34_telemetry_path)
    summaries = v363_benchmark.get("summaries", [])
    ext_map = v363_benchmark.get("extended_summaries", {})
    gate = v363_benchmark.get("gate_assessment", {})

    comparisons: List[Dict[str, Any]] = []
    for s in summaries:
        cfg_name = s["config_name"]
        ext = ext_map.get(cfg_name, {})
        comparisons.append(
            {
                "config_name": cfg_name,
                "v34_verified_success_pct": v34.task_level_hidden_pass_pct,
                "v363_verified_success_pct": s["verified_success_rate_mean_pct"],
                "v363_public_verified_pct": ext.get("public_verified_success_mean_pct"),
                "v363_min_run_verified_pct": ext.get("min_individual_run_verified_pct"),
                "v34_hidden_invariant_survival_pct": v34.invariant_level_pass_pct,
                "v363_hidden_invariant_survival_pct": s["hidden_invariant_survival_mean_pct"],
                "v34_false_acceptance_rate_pct": v34.false_acceptance_rate_of_commits_pct,
                "v363_false_acceptance_rate_pct": ext.get("false_acceptance_rate_pct"),
                "v34_oracle_abort_count": v34.oracle_abort_count,
                "v363_oracle_abort_count": ext.get("qa_oracle_aborts_count"),
                "v363_qa_coverage_pass_rate_pct": ext.get("qa_coverage_pass_rate_pct"),
                "v363_rework_recovery_hidden_pct": ext.get("rework_recovery_hidden_pct"),
                "v363_rework_recovery_public_pct": ext.get("rework_recovery_public_pct"),
            }
        )

    return {
        "v34_baseline": v34.to_dict(),
        "v363_gate_verdict": gate.get("verdict"),
        "v363_certified": gate.get("certified"),
        "v363_failing_gates": gate.get("failing_gates", []),
        "comparisons": comparisons,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="QuantumFlex v3.6.3 Empirical Validation Harness")
    parser.add_argument("--stage", required=True, choices=["qa", "verifier", "recovery", "benchmark"])
    parser.add_argument("--qa-model", default=None)
    parser.add_argument("--auditor-model", default=None)
    parser.add_argument("--developer-model", default="qwen2.5-coder:7b")
    parser.add_argument("--verifier-model", default="qwen2.5-coder:1.5b")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--task-limit", type=int, default=None)
    parser.add_argument("--require-weight-diversity", action="store_true")
    parser.add_argument("--configs", nargs="+", default=["qwen25_7b_baseline"])
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--fresh", action="store_true", help="Ignore prior checkpoints and run all Stage 1 & 2 tasks live")
    args = parser.parse_args()

    if args.stage == "qa":
        out = args.output or (LOGS_DIR / "v3_6_3_stage12_qa_validation.json")
        res = asyncio.run(
            run_stage12_live_qa_validation(
                qa_model=args.qa_model,
                auditor_model=args.auditor_model,
                output_path=out,
                task_limit=args.task_limit,
                fresh=args.fresh,
            )
        )
        print(json.dumps({k: v for k, v in res.items() if k != "tasks"}, indent=2))
        return 0

    if args.stage == "verifier":
        out = args.output or (LOGS_DIR / "v3_6_3_stage3_verifier_validation.json")
        res = asyncio.run(
            run_stage3_verifier_validation(
                verifier_model=args.verifier_model,
                developer_model=args.developer_model,
                output_path=out,
            )
        )
        print(json.dumps({k: v for k, v in res.items() if k != "cases"}, indent=2))
        return 0 if res["all_matched"] else 1

    if args.stage == "recovery":
        out = args.output or (LOGS_DIR / "v3_6_3_stage4_recovery_validation.json")
        res = asyncio.run(
            run_stage4_recovery_validation(
                developer_model=args.developer_model,
                verifier_model=args.verifier_model,
                output_path=out,
            )
        )
        print(json.dumps(res, indent=2))
        return 0 if (res["recovery_succeeded_count"] == res["scenarios_count"] and res["all_initial_failures_preserved"]) else 1

    if args.stage == "benchmark":
        out = args.output or (LOGS_DIR / "v3_6_3_benchmark_certification_telemetry.json")
        raw = asyncio.run(
            run_v36_sovereign_evaluation(
                config_names=args.configs,
                runs=args.runs,
                task_limit=args.task_limit,
                architect_model=args.verifier_model,
                baseline_model=args.developer_model,
                amara_model=args.verifier_model,
                verifier_model=args.verifier_model,
                require_weight_diversity=args.require_weight_diversity,
                enforce_qa_coverage_gate=True,
                qa_before_developer=True,
                phi_egress_leaks=0,
                cross_classification_leaks=0,
                output_path=out,
            )
        )
        comp = compare_against_v34(raw)
        comp_path = LOGS_DIR / "v3_6_3_v34_comparison_report.json"
        comp_path.write_text(json.dumps(comp, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(comp, indent=2))
        return 0 if raw["gate_assessment"]["certified"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
