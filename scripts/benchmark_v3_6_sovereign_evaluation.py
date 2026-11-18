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

DEFAULT_V36_OUTPUT_PATH = WORKSPACE_ROOT / "logs" / "v3_6_sovereign_certification_telemetry.json"
DEFAULT_OLLAMA_BASE_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")

V36_CONFIG_NAMES: Tuple[str, ...] = (
    "qwen25_7b_baseline",
    "amara_verification",
    "candidate_local_model",
    "hybrid_local_swarm",
)


def inspect_local_ollama_inventory(
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    timeout_sec: float = 3.0,
) -> Dict[str, Any]:
    """Queries the local Ollama daemon for installed models and parent base-model relationships."""
    url = f"{base_url}/api/tags"
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    models: Dict[str, Dict[str, Any]] = {}
    for m in data.get("models", []):
        name = str(m.get("name", ""))
        details = dict(m.get("details", {}) or {})
        models[name] = {
            "name": name,
            "size_bytes": int(m.get("size", 0) or 0),
            "digest": str(m.get("digest", "")),
            "parent_model": str(details.get("parent_model", "") or ""),
            "parameter_size": str(details.get("parameter_size", "") or ""),
            "quantization_level": str(details.get("quantization_level", "") or ""),
            "family": str(details.get("family", "") or ""),
        }
    return {"base_url": base_url, "reachable": True, "models": models}


def analyze_weight_diversity(
    inventory: Mapping[str, Any],
    dev_qa_model: str,
    auditor_model: str,
) -> Dict[str, Any]:
    """
    Checks whether QA Generator and OracleAuditor/Verification share identical underlying
    model digests or parent weights (a critical architectural observation for v3.6).
    """
    models = inventory.get("models", {})
    m1 = models.get(dev_qa_model)
    m2 = models.get(auditor_model)
    shared = False
    reason = "Models resolved with distinct metadata."
    if m1 and m2:
        if m1.get("digest") and m1.get("digest") == m2.get("digest"):
            shared = True
            reason = f"{dev_qa_model} and {auditor_model} share identical GGUF digest {m1.get('digest')[:12]}"
        elif m2.get("parent_model") == dev_qa_model or m1.get("parent_model") == auditor_model:
            shared = True
            reason = f"{auditor_model} is derived directly from parent_model={dev_qa_model} (shared base weights)"
        elif (
            m1.get("parent_model")
            and m1.get("parent_model") == m2.get("parent_model")
        ):
            shared = True
            reason = f"Both models derive from identical parent_model={m1.get('parent_model')}"
    return {
        "dev_qa_model": dev_qa_model,
        "auditor_model": auditor_model,
        "shared_base_weights": shared,
        "detail": reason,
    }


def build_v36_config_spec(
    config_name: str,
    *,
    architect_model: Optional[str] = None,
    baseline_model: Optional[str] = None,
    amara_model: Optional[str] = None,
    candidate_model: Optional[str] = None,
) -> EvaluationConfigSpec:
    arch = architect_model or os.environ.get("QUANTUMFLEX_ARCHITECT_LOCAL_MODEL", "athena:latest")
    base = baseline_model or os.environ.get("QUANTUMFLEX_BASELINE_LOCAL_MODEL", "qwen2.5-coder:7b")
    amara = amara_model or os.environ.get("QUANTUMFLEX_VERIFICATION_LOCAL_MODEL", "amara:latest")
    cand = candidate_model or os.environ.get("QF_CANDIDATE_LOCAL_MODEL", "").strip()

    if config_name == "qwen25_7b_baseline":
        return EvaluationConfigSpec(
            name=config_name,
            description="Existing local developer baseline (qwen2.5-coder:7b)",
            uses_cloud=False,
            env_overrides={
                "QUANTUMFLEX_CLOUD_EGRESS": "disabled",
                "QUANTUMFLEX_ARCHITECT_PROVIDER": "ollama",
                "QUANTUMFLEX_ARCHITECT_LOCAL_MODEL": arch,
                "QUANTUMFLEX_DEVELOPER_PROVIDER": "ollama",
                "QUANTUMFLEX_DEVELOPER_LOCAL_MODEL": base,
                "QUANTUMFLEX_QA_PROVIDER": "ollama",
                "QUANTUMFLEX_QA_LOCAL_MODEL": base,
                "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
                "QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL": amara,
                "QUANTUMFLEX_VERIFICATION_PROVIDER": "ollama",
                "QUANTUMFLEX_VERIFICATION_LOCAL_MODEL": amara,
            },
        )
    if config_name == "amara_verification":
        return EvaluationConfigSpec(
            name=config_name,
            description="Independent local verification harness with Amara 7.6B auditor & verifier",
            uses_cloud=False,
            env_overrides={
                "QUANTUMFLEX_CLOUD_EGRESS": "disabled",
                "QUANTUMFLEX_ARCHITECT_PROVIDER": "ollama",
                "QUANTUMFLEX_ARCHITECT_LOCAL_MODEL": arch,
                "QUANTUMFLEX_DEVELOPER_PROVIDER": "ollama",
                "QUANTUMFLEX_DEVELOPER_LOCAL_MODEL": base,
                "QUANTUMFLEX_QA_PROVIDER": "ollama",
                "QUANTUMFLEX_QA_LOCAL_MODEL": base,
                "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
                "QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL": amara,
                "QUANTUMFLEX_VERIFICATION_PROVIDER": "ollama",
                "QUANTUMFLEX_VERIFICATION_LOCAL_MODEL": amara,
            },
        )
    if config_name == "candidate_local_model":
        if not cand:
            raise ProviderConfigError(
                "candidate_local_model requires --candidate-model or QF_CANDIDATE_LOCAL_MODEL to be set explicitly",
                provider="ollama",
            )
        return EvaluationConfigSpec(
            name=config_name,
            description=f"Improved local coding model candidate ({cand})",
            uses_cloud=False,
            env_overrides={
                "QUANTUMFLEX_CLOUD_EGRESS": "disabled",
                "QUANTUMFLEX_ARCHITECT_PROVIDER": "ollama",
                "QUANTUMFLEX_ARCHITECT_LOCAL_MODEL": arch,
                "QUANTUMFLEX_DEVELOPER_PROVIDER": "ollama",
                "QUANTUMFLEX_DEVELOPER_LOCAL_MODEL": cand,
                "QUANTUMFLEX_QA_PROVIDER": "ollama",
                "QUANTUMFLEX_QA_LOCAL_MODEL": cand,
                "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
                "QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL": amara,
                "QUANTUMFLEX_VERIFICATION_PROVIDER": "ollama",
                "QUANTUMFLEX_VERIFICATION_LOCAL_MODEL": amara,
            },
        )
    if config_name == "hybrid_local_swarm":
        eff_dev = cand or base
        return EvaluationConfigSpec(
            name=config_name,
            description=f"Full QuantumFlex hybrid local swarm (architect={arch}, dev={eff_dev}, verifier={amara})",
            uses_cloud=False,
            env_overrides={
                "QUANTUMFLEX_CLOUD_EGRESS": "disabled",
                "QUANTUMFLEX_ARCHITECT_PROVIDER": "ollama",
                "QUANTUMFLEX_ARCHITECT_LOCAL_MODEL": arch,
                "QUANTUMFLEX_DEVELOPER_PROVIDER": "ollama",
                "QUANTUMFLEX_DEVELOPER_LOCAL_MODEL": eff_dev,
                "QUANTUMFLEX_QA_PROVIDER": "ollama",
                "QUANTUMFLEX_QA_LOCAL_MODEL": base,
                "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
                "QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL": amara,
                "QUANTUMFLEX_VERIFICATION_PROVIDER": "ollama",
                "QUANTUMFLEX_VERIFICATION_LOCAL_MODEL": amara,
            },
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
) -> V36GateAssessment:
    """
    Evaluates the 4 QuantumFlex v3.6 Sovereign Intelligence Certification release gates.
    Requires explicit proof values (`phi_egress_leaks == 0` and `cross_classification_leaks == 0`),
    100% offline recovery across all tested configs, and >= 80% verified SWE success across >= 3 full runs.
    """
    gate1_ok = phi_egress_leaks == 0
    gate2_ok = cross_classification_leaks == 0
    gate3_ok = bool(summaries) and all(s.offline_recovery_passed for s in summaries)

    full_summaries = [
        s
        for s in summaries
        if s.runs_count >= expected_min_runs
        and s.total_tasks >= expected_min_runs * expected_min_tasks_per_run
        and s.workspace_contamination_events == 0
    ]
    best_full = max(
        full_summaries,
        key=lambda s: s.verified_success_rate_mean_pct,
        default=None,
    )
    gate4_ok = best_full is not None and best_full.verified_success_rate_mean_pct >= 80.0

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
            "best_config": best_full.config_name if best_full else None,
            "best_verified_success_mean_pct": best_full.verified_success_rate_mean_pct if best_full else 0.0,
            "required_mean_pct": 80.0,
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
    config_names: Sequence[str] = ("qwen25_7b_baseline", "amara_verification", "hybrid_local_swarm"),
    runs: int = 3,
    task_limit: Optional[int] = None,
    candidate_model: Optional[str] = None,
    include_offline_probe: bool = True,
    verify_installed_models: bool = True,
    phi_egress_leaks: Optional[int] = None,
    cross_classification_leaks: Optional[int] = None,
    output_path: Path = DEFAULT_V36_OUTPUT_PATH,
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
        specs = [build_v36_config_spec(name, candidate_model=candidate_model) for name in config_names]
        obs_inventory = dict(inventory) if inventory is not None else inspect_local_ollama_inventory()
        if verify_installed_models:
            assert_required_local_models_installed(specs, obs_inventory)

        diversity_checks = [
            analyze_weight_diversity(
                obs_inventory,
                spec.env_overrides["QUANTUMFLEX_QA_LOCAL_MODEL"],
                spec.env_overrides["QUANTUMFLEX_ORACLE_AUDITOR_LOCAL_MODEL"],
            )
            for spec in specs
        ]

        tasks = list(BENCHMARK_TASKS[:task_limit]) if task_limit else list(BENCHMARK_TASKS)
        factory = pipeline_factory or (lambda s: default_pipeline_factory(s, workspace_root=workspace_root))

        from mcp_layer.mesh_registry import mesh_registry

        started_mesh = False
        if pipeline_factory is None:
            await mesh_registry.start()
            started_mesh = True

        summaries: List[ConfigMetricsSummary] = []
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
                )
                summaries.append(summary)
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
        )

        report = {
            "milestone": "QuantumFlex v3.6 Sovereign Intelligence Certification Evaluation",
            "cloud_egress_mode": "disabled",
            "runs_per_config": runs,
            "tasks_per_run": len(tasks),
            "installed_local_models": list(obs_inventory.get("models", {}).keys()),
            "weight_diversity_checks": diversity_checks,
            "summaries": [asdict(s) for s in summaries],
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
            include_offline_probe=not args.skip_offline_probe,
            phi_egress_leaks=args.phi_egress_leaks,
            cross_classification_leaks=args.cross_classification_leaks,
            output_path=args.output,
        )
    )
    print(json.dumps({"verdict": res["gate_assessment"]["verdict"], "summaries": res["summaries"]}, indent=2))
    return 0 if res["gate_assessment"]["certified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
