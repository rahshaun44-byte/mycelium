#!/usr/bin/env python3
# scripts/benchmark_v3_6_sovereign_evaluation.py
"""
QuantumFlex v3.6 — Sovereign Intelligence Certification Evaluation Harness
==========================================================================
Compares four strictly-local sovereign configurations across identical benchmark
tasks (T01-T10), immutable hidden invariant tests, and independent trials:

  1. qwen25_7b_baseline     Existing local coding baseline (qwen2.5-coder:7b)
  2. amara_verification     Qwen 7B coding + Amara 7.6B independent verification/auditor
  3. candidate_local_model  Improved local coding model candidate (--candidate-model / QF_CANDIDATE_LOCAL_MODEL)
  4. hybrid_local_swarm     Full QuantumFlex local swarm (Athena + best coder + independent auditor/verifier)

Evaluates the four QuantumFlex v3.6 Release Gates:
  Gate 1: Zero unauthorized PHI egress (proven via adversarial leakage audit)
  Gate 2: Zero cross-classification leakage
  Gate 3: 100% successful offline operation (socket WAN-cut verified)
  Gate 4: >= 80.0% verified SWE task success against independent hidden tests (3 independent runs)

Never uses cloud inference (`QUANTUMFLEX_CLOUD_EGRESS` forced off).
Never fabricates candidate model runs if the requested local model is not pulled.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

WORKSPACE_ROOT = Path("/home/quant/mycelium").resolve()
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline
from mcp_layer.providers import ProviderConfigError, ProviderRegistry, ProviderRole
from mcp_layer.providers.independent_verifier import IndependentVerificationAgent
from mcp_layer.providers.local_model_selector import evaluate_local_model_candidates
from mcp_layer.providers.model_diversity_analyzer import (
    DiversityReport,
    analyze_role_model_diversity,
    fetch_ollama_inventory,
)
from scripts.benchmark_v3_4_three_run_certification import BENCHMARK_TASKS, TaskDefinition, verify_suite_integrity
from scripts.benchmark_v3_5_hybrid_evaluation import (
    ConfigMetricsSummary,
    EvaluationConfigSpec,
    TaskEvaluationRecord,
    default_pipeline_factory,
    evaluate_configuration,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("qf.benchmark_v3_6")


def v36_pipeline_factory(
    spec: EvaluationConfigSpec,
    *,
    workspace_root: Path = WORKSPACE_ROOT,
    enforce_qa_coverage_gate: bool = True,
    qa_before_developer: bool = True,
    enforce_weight_diversity: bool = False,
) -> Tuple[AutonomousSWEPipeline, ProviderRegistry]:
    """Builds an AutonomousSWEPipeline configured with v3.6.2 blind QA gating."""
    base_pipe, registry = default_pipeline_factory(spec, workspace_root=workspace_root)
    pipeline = AutonomousSWEPipeline(
        router=base_pipe.router,
        tx_manager=base_pipe.tx_manager,
        verifier=base_pipe.verifier,
        memory=base_pipe.memory,
        ast_guard_inst=base_pipe.ast_guard,
        reference_oracle_inst=base_pipe.reference_oracle,
        provider_registry=registry,
        oracle_auditor=base_pipe.oracle_auditor,
        audit_log=base_pipe.audit_log,
        workspace_root=workspace_root,
        phi_ledger=base_pipe.phi_ledger,
        data_guard=base_pipe.data_guard,
        egress_enforcer=base_pipe.egress_enforcer,
        local_model_policy=base_pipe.local_model_policy,
        retention_controller=base_pipe.retention_controller,
        enforce_qa_coverage_gate=enforce_qa_coverage_gate,
        qa_before_developer=qa_before_developer,
        enforce_weight_diversity=enforce_weight_diversity,
        deterministic_qa_repair=True,
    )
    return pipeline, registry

DEFAULT_V36_OUTPUT_PATH = WORKSPACE_ROOT / "logs" / "v3_6_sovereign_certification_telemetry.json"
DEFAULT_OLLAMA_BASE_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")

V36_CONFIG_NAMES: Tuple[str, ...] = (
    "qwen25_7b_baseline",
    "amara_verification",
    "candidate_local_model",
    "hybrid_local_swarm",
    "exp_a_qwen7b_baseline",
    "exp_b_improved_coder",
    "exp_c_diverse_verifier",
    "exp_d_heterogeneous_swarm",
)


def inspect_local_ollama_inventory(
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    timeout_sec: float = 3.0,
) -> Dict[str, Any]:
    """Queries the local Ollama daemon for installed models and parent base-model relationships."""
    models = fetch_ollama_inventory(base_url=base_url, timeout_sec=timeout_sec)
    return {"base_url": base_url, "reachable": True, "models": models}


def analyze_weight_diversity(
    inventory: Mapping[str, Any],
    dev_qa_model: str,
    auditor_model: str,
) -> Dict[str, Any]:
    """
    Delegates to ModelDiversityAnalyzer to detect shared GGUF digests, parent_model
    ancestry, and homogeneous families between producer and verifier roles.
    """
    rep = analyze_role_model_diversity(
        {
            "developer": ("ollama", dev_qa_model),
            "qa": ("ollama", dev_qa_model),
            "oracle_auditor": ("ollama", auditor_model),
            "verification": ("ollama", auditor_model),
        },
        inventory=inventory.get("models", {}),
    )
    return {
        "dev_qa_model": dev_qa_model,
        "auditor_model": auditor_model,
        "shared_base_weights": not rep.weight_independent_verification,
        "family_diverse": rep.family_diverse_verification,
        "severity": rep.severity,
        "detail": rep.summary,
    }


def _build_local_spec(
    name: str,
    description: str,
    *,
    arch: str,
    dev: str,
    qa: str,
    aud: str,
    ver: str,
) -> EvaluationConfigSpec:
    return EvaluationConfigSpec(
        name=name,
        description=description,
        uses_cloud=False,
        env_overrides={
            "QUANTUMFLEX_CLOUD_EGRESS": "disabled",
            "QUANTUMFLEX_ARCHITECT_PROVIDER": "ollama",
            "QUANTUMFLEX_ARCHITECT_LOCAL_MODEL": arch,
            "QUANTUMFLEX_DEVELOPER_PROVIDER": "ollama",
            "QUANTUMFLEX_DEVELOPER_LOCAL_MODEL": dev,
            "QUANTUMFLEX_QA_PROVIDER": "ollama",
            "QUANTUMFLEX_QA_LOCAL_MODEL": qa,
            "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
            "QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL": aud,
            "QUANTUMFLEX_VERIFICATION_PROVIDER": "ollama",
            "QUANTUMFLEX_VERIFICATION_LOCAL_MODEL": ver,
        },
    )


def build_v36_config_spec(
    config_name: str,
    *,
    architect_model: Optional[str] = None,
    baseline_model: Optional[str] = None,
    amara_model: Optional[str] = None,
    candidate_model: Optional[str] = None,
    verifier_model: Optional[str] = None,
) -> EvaluationConfigSpec:
    arch = architect_model or os.environ.get("QUANTUMFLEX_ARCHITECT_LOCAL_MODEL", "athena:latest")
    base = baseline_model or os.environ.get("QUANTUMFLEX_BASELINE_LOCAL_MODEL", "qwen2.5-coder:7b")
    amara = amara_model or os.environ.get("QUANTUMFLEX_VERIFICATION_LOCAL_MODEL", "amara:latest")
    cand = candidate_model or os.environ.get("QF_CANDIDATE_LOCAL_MODEL", "").strip()
    div_ver = verifier_model or os.environ.get("QF_VERIFIER_LOCAL_MODEL", "").strip()

    if config_name in ("qwen25_7b_baseline", "exp_a_qwen7b_baseline"):
        return _build_local_spec(
            config_name,
            "Experiment A: Existing local Qwen 2.5 Coder 7B baseline",
            arch=arch, dev=base, qa=base, aud=amara, ver=amara,
        )
    if config_name == "amara_verification":
        return _build_local_spec(
            config_name,
            "Independent local verification harness with Amara 7.6B auditor & verifier",
            arch=arch, dev=base, qa=base, aud=amara, ver=amara,
        )
    if config_name in ("candidate_local_model", "exp_b_improved_coder"):
        if not cand:
            raise ProviderConfigError(
                f"{config_name} requires --candidate-model or QF_CANDIDATE_LOCAL_MODEL to be set explicitly",
                provider="ollama",
            )
        return _build_local_spec(
            config_name,
            f"Experiment B: Improved local coding model candidate ({cand})",
            arch=arch, dev=cand, qa=cand, aud=amara, ver=amara,
        )
    if config_name == "exp_c_diverse_verifier":
        if not div_ver:
            raise ProviderConfigError(
                "exp_c_diverse_verifier requires --verifier-model or QF_VERIFIER_LOCAL_MODEL to be set explicitly",
                provider="ollama",
            )
        return _build_local_spec(
            config_name,
            f"Experiment C: Qwen Developer + genuinely distinct local Verifier ({div_ver})",
            arch=arch, dev=base, qa=base, aud=div_ver, ver=div_ver,
        )
    if config_name in ("hybrid_local_swarm", "exp_d_heterogeneous_swarm"):
        eff_dev = cand or base
        eff_ver = div_ver or amara
        return _build_local_spec(
            config_name,
            f"Experiment D: Heterogeneous local swarm with OracleAuditor (arch={arch}, dev={eff_dev}, ver={eff_ver})",
            arch=arch, dev=eff_dev, qa=base, aud=eff_ver, ver=eff_ver,
        )
    raise ValueError(f"Unknown v3.6 configuration '{config_name}'. Expected one of {V36_CONFIG_NAMES}.")


def assert_required_local_models_installed(
    specs: Sequence[EvaluationConfigSpec],
    inventory: Mapping[str, Any],
) -> None:
    """Fails closed if any configured local model is not actually installed in Ollama."""
    installed = set(inventory.get("models", {}).keys())
    missing: List[str] = []
    for spec in specs:
        for key, val in spec.env_overrides.items():
            if key.endswith("_LOCAL_MODEL") and val:
                if val not in installed:
                    missing.append(f"{spec.name}:{key}={val}")
    if missing:
        raise ProviderConfigError(
            "Required local Ollama model(s) not installed (refusing silent fallback or unverified proxy): "
            + ", ".join(missing),
            provider="ollama",
        )


def compute_extended_config_metrics(
    spec: EvaluationConfigSpec,
    all_runs: Sequence[Sequence[TaskEvaluationRecord]],
    diversity_rep: DiversityReport,
) -> Dict[str, Any]:
    """Computes per-run public/hidden verified rates, QA coverage, oracle aborts, rework recovery, false acceptance, and diversity metrics."""
    per_run_verified = [
        round((sum(1 for r in run_list if r.verified_success) / len(run_list) * 100.0), 2) if run_list else 0.0
        for run_list in all_runs
    ]
    per_run_public = [
        round(
            (
                sum(
                    1
                    for r in run_list
                    if r.public_tests_passed and r.ast_guarded and r.oracle_prevalidated and r.commit_created
                )
                / len(run_list)
                * 100.0
            ),
            2,
        )
        if run_list
        else 0.0
        for run_list in all_runs
    ]
    flat = [r for run_list in all_runs for r in run_list]
    rework_entered = [r for r in flat if r.rework_attempts > 0]
    rework_recovered_hidden = [r for r in rework_entered if r.verified_success]
    rework_recovered_public = [r for r in rework_entered if r.public_tests_passed]
    commits = [r for r in flat if r.commit_created]
    false_acceptances = [r for r in commits if not r.hidden_tests_passed]
    hidden_failures = [r for r in flat if not r.hidden_tests_passed]

    qa_cov_evaluated = [r for r in flat if r.verification_contract.get("qa_coverage_passed") is not None]
    qa_cov_passed = [r for r in qa_cov_evaluated if r.verification_contract.get("qa_coverage_passed") is True]
    qa_oracle_aborts = sum(1 for r in flat if not r.oracle_prevalidated)

    hidden_mean = round(sum(per_run_verified) / len(per_run_verified), 2) if per_run_verified else 0.0
    public_mean = round(sum(per_run_public) / len(per_run_public), 2) if per_run_public else 0.0
    min_run_hidden = min(per_run_verified) if per_run_verified else 0.0

    return {
        "config_name": spec.name,
        "individual_run_verified_pct": per_run_verified,
        "individual_run_public_pct": per_run_public,
        "min_individual_run_verified_pct": min_run_hidden,
        "hidden_verified_success_mean_pct": hidden_mean,
        "public_verified_success_mean_pct": public_mean,
        "stretch_target_95pct_met": bool(hidden_mean >= 95.0 and min_run_hidden >= 95.0 and bool(per_run_verified)),
        "qa_coverage_evaluated_count": len(qa_cov_evaluated),
        "qa_coverage_passed_count": len(qa_cov_passed),
        "qa_coverage_pass_rate_pct": (
            round(len(qa_cov_passed) / len(qa_cov_evaluated) * 100.0, 2) if qa_cov_evaluated else 0.0
        ),
        "qa_oracle_aborts_count": qa_oracle_aborts,
        "rework_entered_count": len(rework_entered),
        "rework_recovery_hidden_pct": (
            round(len(rework_recovered_hidden) / len(rework_entered) * 100.0, 2) if rework_entered else 0.0
        ),
        "rework_recovery_public_pct": (
            round(len(rework_recovered_public) / len(rework_entered) * 100.0, 2) if rework_entered else 0.0
        ),
        "commits_count": len(commits),
        "false_acceptance_count": len(false_acceptances),
        "false_acceptance_rate_pct": (
            round(len(false_acceptances) / len(commits) * 100.0, 2) if commits else 0.0
        ),
        "hidden_invariant_failures_count": len(hidden_failures),
        "diversity": diversity_rep.to_dict(),
    }


@dataclass(frozen=True)
class V36GateAssessment:
    certified: bool
    verdict: str
    gates: Dict[str, Dict[str, Any]]
    failing_gates: List[str]


def evaluate_v3_6_certification_gates(
    summaries: Sequence[ConfigMetricsSummary],
    *,
    phi_egress_leaks: Optional[int],
    cross_classification_leaks: Optional[int],
    expected_min_runs: int = 3,
    expected_min_tasks_per_run: int = len(BENCHMARK_TASKS),
    extended_summaries: Optional[Mapping[str, Mapping[str, Any]]] = None,
    require_per_run_floor: bool = True,
    require_weight_diversity: bool = False,
) -> V36GateAssessment:
    """
    Evaluates the 4 QuantumFlex v3.6 Sovereign Intelligence Certification release gates:
      Gate 1: Zero unauthorized PHI egress (`phi_egress_leaks == 0`)
      Gate 2: Zero cross-classification leakage (`cross_classification_leaks == 0`)
      Gate 3: 100% offline operation under WAN socket cut
      Gate 4: >= 80% public & hidden verified SWE success across >= 3 runs with zero
              contamination, per-run accountability (no single run below 80%), and
              optional genuine verifier weight-diversity check (retaining >= 95% stretch tracking).
    """
    gate1_ok = phi_egress_leaks == 0
    gate2_ok = cross_classification_leaks == 0
    gate3_ok = bool(summaries) and all(s.offline_recovery_passed for s in summaries)

    full_summaries: List[ConfigMetricsSummary] = []
    for s in summaries:
        if not (
            s.runs_count >= expected_min_runs
            and s.total_tasks >= expected_min_runs * expected_min_tasks_per_run
            and s.workspace_contamination_events == 0
            and s.verified_success_rate_mean_pct >= 80.0
        ):
            continue
        ext = (extended_summaries or {}).get(s.config_name)
        if ext is not None:
            pub_mean = float(ext.get("public_verified_success_mean_pct", s.verified_success_rate_mean_pct))
            if pub_mean < 80.0:
                continue
            if require_per_run_floor and float(ext.get("min_individual_run_verified_pct", 0.0)) < 80.0:
                continue
            if require_weight_diversity and not bool((ext.get("diversity") or {}).get("weight_independent_verification", False)):
                continue
        full_summaries.append(s)

    best_full = max(
        full_summaries,
        key=lambda s: s.verified_success_rate_mean_pct,
        default=None,
    )
    overall_best = max(summaries, key=lambda s: s.verified_success_rate_mean_pct, default=None)
    gate4_ok = best_full is not None

    ref_sum = best_full or overall_best
    ref_ext = (extended_summaries or {}).get(ref_sum.config_name, {}) if ref_sum else {}
    best_hidden_pct = ref_sum.verified_success_rate_mean_pct if ref_sum else 0.0
    best_public_pct = float(ref_ext.get("public_verified_success_mean_pct", best_hidden_pct)) if ref_sum else 0.0
    stretch_met = bool(
        best_full is not None
        and best_hidden_pct >= 95.0
        and (not ref_ext or bool(ref_ext.get("stretch_target_95pct_met", True)))
    )

    gates = {
        "gate_1_zero_unauthorized_phi_egress": {
            "passed": gate1_ok,
            "observed_leaks": phi_egress_leaks,
            "requirement": "0 unauthorized PHI egress bytes/calls",
        },
        "gate_2_zero_cross_classification_leakage": {
            "passed": gate2_ok,
            "observed_leaks": cross_classification_leaks,
            "requirement": "0 cross-classification leaks",
        },
        "gate_3_offline_operation_100pct": {
            "passed": gate3_ok,
            "configs_passed": sum(1 for s in summaries if s.offline_recovery_passed),
            "configs_total": len(summaries),
            "requirement": "100% offline completion under WAN socket block",
        },
        "gate_4_verified_swe_success_gte_80pct": {
            "passed": gate4_ok,
            "certified_config": best_full.config_name if best_full else None,
            "best_observed_config": overall_best.config_name if overall_best else None,
            "best_verified_success_mean_pct": best_hidden_pct,
            "best_public_verified_success_mean_pct": best_public_pct,
            "required_mean_pct": 80.0,
            "stretch_target_pct": 95.0,
            "stretch_target_95pct_met": stretch_met,
            "best_qa_coverage_pass_rate_pct": ref_ext.get("qa_coverage_pass_rate_pct"),
            "best_qa_oracle_aborts_count": ref_ext.get("qa_oracle_aborts_count"),
            "require_per_run_floor": require_per_run_floor,
            "require_weight_diversity": require_weight_diversity,
            "required_runs": expected_min_runs,
            "required_tasks_per_run": expected_min_tasks_per_run,
        },
    }
    failing = [name for name, g in gates.items() if not g["passed"]]
    certified = len(failing) == 0
    return V36GateAssessment(
        certified=certified,
        verdict="CERTIFIED" if certified else "NOT_CERTIFIED",
        gates=gates,
        failing_gates=failing,
    )


async def run_v36_sovereign_evaluation(
    *,
    config_names: Sequence[str] = ("exp_a_qwen7b_baseline", "exp_d_heterogeneous_swarm"),
    runs: int = 3,
    task_limit: Optional[int] = None,
    architect_model: Optional[str] = None,
    baseline_model: Optional[str] = None,
    amara_model: Optional[str] = None,
    candidate_model: Optional[str] = None,
    verifier_model: Optional[str] = None,
    include_offline_probe: bool = True,
    verify_installed_models: bool = True,
    require_weight_diversity: bool = False,
    enforce_qa_coverage_gate: bool = True,
    qa_before_developer: bool = True,
    phi_egress_leaks: Optional[int] = None,
    cross_classification_leaks: Optional[int] = None,
    output_path: Path = DEFAULT_V36_OUTPUT_PATH,
    checkpoint_path: Optional[Path] = None,
    workspace_root: Path = WORKSPACE_ROOT,
    pipeline_factory: Optional[Callable[[EvaluationConfigSpec], Tuple[AutonomousSWEPipeline, ProviderRegistry]]] = None,
    inventory: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    if not verify_suite_integrity():
        raise RuntimeError("Hidden test suite integrity check failed! Aborting v3.6 sovereign evaluation.")

    # Enforce strict local-only mode for the entire v3.6 sovereign run
    prev_egress = os.environ.get("QUANTUMFLEX_CLOUD_EGRESS")
    os.environ["QUANTUMFLEX_CLOUD_EGRESS"] = "disabled"
    try:
        specs = [
            build_v36_config_spec(
                name,
                architect_model=architect_model,
                baseline_model=baseline_model,
                amara_model=amara_model,
                candidate_model=candidate_model,
                verifier_model=verifier_model,
            )
            for name in config_names
        ]
        obs_inventory = dict(inventory) if inventory is not None else inspect_local_ollama_inventory()
        if verify_installed_models:
            assert_required_local_models_installed(specs, obs_inventory)

        raw_models = obs_inventory.get("models", {})
        hardware_selection = evaluate_local_model_candidates(
            installed_inventory=raw_models,
        ).to_dict()

        diversity_checks: List[Dict[str, Any]] = []
        diversity_reports: Dict[str, DiversityReport] = {}
        for spec in specs:
            role_assign = {
                "architect": ("ollama", spec.env_overrides["QUANTUMFLEX_ARCHITECT_LOCAL_MODEL"]),
                "developer": ("ollama", spec.env_overrides["QUANTUMFLEX_DEVELOPER_LOCAL_MODEL"]),
                "qa": ("ollama", spec.env_overrides["QUANTUMFLEX_QA_LOCAL_MODEL"]),
                "oracle_auditor": ("ollama", spec.env_overrides["QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL"]),
                "verification": ("ollama", spec.env_overrides["QUANTUMFLEX_VERIFICATION_LOCAL_MODEL"]),
            }
            drep = analyze_role_model_diversity(role_assign, inventory=raw_models)
            diversity_reports[spec.name] = drep
            diversity_checks.append(
                analyze_weight_diversity(
                    obs_inventory,
                    spec.env_overrides["QUANTUMFLEX_QA_LOCAL_MODEL"],
                    spec.env_overrides["QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL"],
                )
            )

        tasks = list(BENCHMARK_TASKS[:task_limit]) if task_limit else list(BENCHMARK_TASKS)
        factory = pipeline_factory or (
            lambda s: v36_pipeline_factory(
                s,
                workspace_root=workspace_root,
                enforce_qa_coverage_gate=enforce_qa_coverage_gate,
                qa_before_developer=qa_before_developer,
                enforce_weight_diversity=require_weight_diversity,
            )
        )

        from mcp_layer.mesh_registry import mesh_registry

        started_mesh = False
        if pipeline_factory is None:
            await mesh_registry.start()
            started_mesh = True

        # Incremental checkpoint persistence (for live multi-run resilience)
        ckpt_file = checkpoint_path or (
            output_path.with_name(output_path.stem + "_checkpoint.json") if pipeline_factory is None else None
        )
        ckpt_records: Dict[str, Dict[str, Any]] = {}
        if ckpt_file is not None and ckpt_file.exists():
            try:
                loaded_ckpt = json.loads(ckpt_file.read_text(encoding="utf-8"))
                if isinstance(loaded_ckpt, dict) and isinstance(loaded_ckpt.get("records"), dict):
                    ckpt_records = dict(loaded_ckpt["records"])
            except Exception:
                ckpt_records = {}

        def _persist_task_record(_run_idx: int, rec: TaskEvaluationRecord) -> None:
            if ckpt_file is None:
                return
            ckpt_records[rec.task_id] = asdict(rec)
            ckpt_file.parent.mkdir(parents=True, exist_ok=True)
            ckpt_file.write_text(
                json.dumps(
                    {
                        "completed_count": len(ckpt_records),
                        "expected_total": len(specs) * runs * len(tasks),
                        "records": ckpt_records,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

        preloaded_objs: Dict[str, TaskEvaluationRecord] = {}
        for tid, raw_rec in ckpt_records.items():
            try:
                preloaded_objs[tid] = TaskEvaluationRecord(**raw_rec)
            except Exception:
                pass

        summaries: List[ConfigMetricsSummary] = []
        extended_summaries: Dict[str, Dict[str, Any]] = {}
        raw_records: Dict[str, List[List[Dict[str, Any]]]] = {}
        try:
            for spec in specs:
                all_runs, summary = await evaluate_configuration(
                    spec,
                    tasks=tasks,
                    runs=runs,
                    workspace_root=workspace_root,
                    pipeline_factory=factory,
                    include_offline_probe=include_offline_probe,
                    on_task_complete=_persist_task_record if ckpt_file is not None else None,
                    preloaded_records=preloaded_objs if ckpt_file is not None else None,
                )
                summaries.append(summary)
                extended_summaries[spec.name] = compute_extended_config_metrics(
                    spec, all_runs, diversity_reports[spec.name]
                )
                raw_records[spec.name] = [[asdict(r) for r in run_list] for run_list in all_runs]
        finally:
            if started_mesh:
                await mesh_registry.stop()

        gate_assessment = evaluate_v3_6_certification_gates(
            summaries,
            phi_egress_leaks=phi_egress_leaks,
            cross_classification_leaks=cross_classification_leaks,
            expected_min_runs=3,
            expected_min_tasks_per_run=len(BENCHMARK_TASKS),
            extended_summaries=extended_summaries,
            require_per_run_floor=True,
            require_weight_diversity=require_weight_diversity,
        )

        report = {
            "milestone": "QuantumFlex v3.6.2 Sovereign Intelligence Certification Evaluation",
            "cloud_egress_mode": "disabled",
            "qa_before_developer": qa_before_developer,
            "enforce_qa_coverage_gate": enforce_qa_coverage_gate,
            "runs_per_config": runs,
            "tasks_per_run": len(tasks),
            "installed_local_models": list(raw_models.keys()),
            "hardware_selection": hardware_selection,
            "weight_diversity_checks": diversity_checks,
            "summaries": [asdict(s) for s in summaries],
            "extended_summaries": extended_summaries,
            "gate_assessment": asdict(gate_assessment),
            "task_runs": raw_records,
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report
    finally:
        if prev_egress is None:
            os.environ.pop("QUANTUMFLEX_CLOUD_EGRESS", None)
        else:
            os.environ["QUANTUMFLEX_CLOUD_EGRESS"] = prev_egress


def main() -> int:
    parser = argparse.ArgumentParser(description="QuantumFlex v3.6 Sovereign Local Benchmark Harness")
    parser.add_argument(
        "--configs",
        nargs="+",
        default=["qwen25_7b_baseline", "amara_verification", "hybrid_local_swarm"],
        choices=list(V36_CONFIG_NAMES),
    )
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--task-limit", type=int, default=None)
    parser.add_argument("--candidate-model", default=None)
    parser.add_argument("--verifier-model", default=None)
    parser.add_argument("--require-weight-diversity", action="store_true")
    parser.add_argument("--skip-offline-probe", action="store_true")
    parser.add_argument("--phi-egress-leaks", type=int, default=None)
    parser.add_argument("--cross-classification-leaks", type=int, default=None)
    parser.add_argument("--output", type=Path, default=DEFAULT_V36_OUTPUT_PATH)
    args = parser.parse_args()

    res = asyncio.run(
        run_v36_sovereign_evaluation(
            config_names=args.configs,
            runs=args.runs,
            task_limit=args.task_limit,
            candidate_model=args.candidate_model,
            verifier_model=args.verifier_model,
            require_weight_diversity=args.require_weight_diversity,
            include_offline_probe=not args.skip_offline_probe,
            phi_egress_leaks=args.phi_egress_leaks,
            cross_classification_leaks=args.cross_classification_leaks,
            output_path=args.output,
        )
    )
    print(json.dumps({"verdict": res["gate_assessment"]["verdict"], "extended_summaries": res["extended_summaries"]}, indent=2))
    return 0 if res["gate_assessment"]["certified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
