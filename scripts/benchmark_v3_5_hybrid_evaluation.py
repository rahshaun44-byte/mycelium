#!/usr/bin/env python3
# scripts/benchmark_v3_5_hybrid_evaluation.py
"""
QuantumFlex v3.5 Stage 5 — Controlled Hybrid Intelligence Evaluation Harness
===========================================================================
Compares three model routing configurations across identical tasks, identical
deterministic gates (AST Guard, Reference Oracle, Hidden Invariants), and
independent trials:

  1. local_only         Athena + Qwen 7B + Amara (100% local Ollama cluster)
  2. claude_arch_dev    Claude Architect & Developer + Local QA & Verification
  3. claude_arch_dev_qa Claude Architect, Developer & QA + Independent Local Verification

Mandatory Metrics Computed (Condition-6 Honest Scoring):
  * Verified Task Success Rate (%)   Only commits passing ALL 6 gates + hidden tests
  * Oracle False Rejection Rate (%)  (Valid Tests Rejected / Total Oracle Rejections) * 100
  * Hidden Invariant Survival (%)    Tasks passing immutable hidden suites / Total tasks
  * First-Attempt Success Rate (%)   Verified tasks succeeding with 0 rework attempts
  * Cost per Verified Task (USD)     Total provider USD spend / Verified task count
  * Execution Latency (ms)           Mean and StdDev duration per task
  * Offline Recovery Rate (%)        Socket-WAN-cut fallback completion check

Safety Guardrail:
  Configurations invoking cloud providers REFUSE to run live unless
  --authorize-live-claude, ANTHROPIC_API_KEY, and QF_ALLOW_CLOUD_EGRESS=1
  (or QUANTUMFLEX_CLOUD_EGRESS=enabled) are all explicitly present.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import socket
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

WORKSPACE_ROOT = Path("/home/quant/mycelium").resolve()
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline, SWEPipelineReport
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.providers import (
    OracleAuditor,
    ProviderConfigError,
    ProviderRegistry,
    ProviderRole,
    load_role_configs,
)
from mcp_layer.providers.anthropic_provider import cloud_egress_enabled
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.reference_oracle import ReferenceOracle
from mcp_layer.shared_working_memory import SharedWorkingMemory
from scripts.benchmark_v3_4_three_run_certification import (
    BENCHMARK_TASKS,
    REF_IMPL_DIR,
    TaskDefinition,
    run_hidden_tests_against_worktree,
    verify_suite_integrity,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("qf.benchmark_v3_5")

DEFAULT_OUTPUT_PATH = WORKSPACE_ROOT / "logs" / "v3_5_stage5_hybrid_evaluation_telemetry.json"

ALL_CONFIG_NAMES: Tuple[str, ...] = (
    "local_only",
    "claude_arch_dev",
    "claude_arch_dev_qa",
)


@dataclass(frozen=True)
class EvaluationConfigSpec:
    name: str
    description: str
    uses_cloud: bool
    env_overrides: Dict[str, str]


@dataclass
class TaskEvaluationRecord:
    config_name: str
    run_index: int
    task_id: str
    component_name: str
    verified_success: bool  # Condition-6: commit AND hidden tests passed
    first_attempt_verified: bool
    public_tests_passed: bool
    ast_guarded: bool
    oracle_prevalidated: bool
    oracle_verdict: str
    oracle_rejected: bool
    oracle_false_rejection: bool
    hidden_tests_passed: bool
    hidden_tests_count: int
    commit_created: bool
    commit_sha: Optional[str]
    rework_attempts: int
    duration_ms: float
    cost_usd: float
    input_tokens: int
    output_tokens: int
    workspace_clean: bool
    verification_contract: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ConfigMetricsSummary:
    config_name: str
    description: str
    runs_count: int
    total_tasks: int
    verified_success_rate_mean_pct: float
    verified_success_rate_std_pct: float
    oracle_false_rejection_rate_pct: float
    total_oracle_rejections: int
    total_oracle_false_rejections: int
    hidden_invariant_survival_mean_pct: float
    hidden_invariant_survival_std_pct: float
    first_attempt_success_mean_pct: float
    first_attempt_success_std_pct: float
    cost_per_verified_task_usd: Optional[float]
    total_cost_usd: float
    latency_mean_ms: float
    latency_std_ms: float
    offline_recovery_passed: bool
    offline_recovery_details: str
    workspace_contamination_events: int


def build_config_env(
    config_name: str,
    *,
    base_env: Optional[Mapping[str, str]] = None,
) -> EvaluationConfigSpec:
    """Builds role provider configuration resolving cloud model IDs strictly from env."""
    src = os.environ if base_env is None else base_env
    arch_model = src.get("QUANTUMFLEX_ARCHITECT_MODEL", "").strip()
    dev_model = src.get("QUANTUMFLEX_DEVELOPER_MODEL", "").strip()
    qa_model = src.get("QUANTUMFLEX_QA_MODEL", "").strip()

    if config_name == "local_only":
        return EvaluationConfigSpec(
            name="local_only",
            description="Existing local-only models (Athena, Qwen 7B, Amara)",
            uses_cloud=False,
            env_overrides={
                "QUANTUMFLEX_ARCHITECT_PROVIDER": "ollama",
                "QUANTUMFLEX_QA_PROVIDER": "ollama",
                "QUANTUMFLEX_DEVELOPER_PROVIDER": "ollama",
                "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
                "QUANTUMFLEX_VERIFICATION_PROVIDER": "ollama",
            },
        )
    if config_name == "claude_arch_dev":
        return EvaluationConfigSpec(
            name="claude_arch_dev",
            description="Claude-assisted architecture & development + local QA/auditor/verification",
            uses_cloud=True,
            env_overrides={
                "QUANTUMFLEX_ARCHITECT_PROVIDER": "anthropic",
                "QUANTUMFLEX_ARCHITECT_MODEL": arch_model,
                "QUANTUMFLEX_DEVELOPER_PROVIDER": "anthropic",
                "QUANTUMFLEX_DEVELOPER_MODEL": dev_model,
                "QUANTUMFLEX_QA_PROVIDER": "ollama",
                "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
                "QUANTUMFLEX_VERIFICATION_PROVIDER": "ollama",
            },
        )
    if config_name == "claude_arch_dev_qa":
        return EvaluationConfigSpec(
            name="claude_arch_dev_qa",
            description="Claude-assisted architecture, development & QA + independent local verification",
            uses_cloud=True,
            env_overrides={
                "QUANTUMFLEX_ARCHITECT_PROVIDER": "anthropic",
                "QUANTUMFLEX_ARCHITECT_MODEL": arch_model,
                "QUANTUMFLEX_DEVELOPER_PROVIDER": "anthropic",
                "QUANTUMFLEX_DEVELOPER_MODEL": dev_model,
                "QUANTUMFLEX_QA_PROVIDER": "anthropic",
                "QUANTUMFLEX_QA_MODEL": qa_model,
                "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
                "QUANTUMFLEX_VERIFICATION_PROVIDER": "ollama",
            },
        )
    raise ValueError(f"Unknown Stage 5 configuration '{config_name}'. Expected one of {ALL_CONFIG_NAMES}.")


def assert_live_cloud_authorized(
    configs: Sequence[EvaluationConfigSpec],
    *,
    authorize_live_claude: bool,
) -> None:
    """Fail-closed authorization gate preventing unapproved live API spend."""
    needs_cloud = any(c.uses_cloud for c in configs)
    if not needs_cloud:
        return
    if not authorize_live_claude:
        raise PermissionError(
            "Live Claude API calls are NOT authorized. Pass --authorize-live-claude with "
            "ANTHROPIC_API_KEY and QF_ALLOW_CLOUD_EGRESS=1 set, or run --configs local_only."
        )
    if not cloud_egress_enabled():
        raise PermissionError(
            "Cloud egress is disabled (set QF_ALLOW_CLOUD_EGRESS=1 or QUANTUMFLEX_CLOUD_EGRESS=enabled)."
        )
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        raise PermissionError("ANTHROPIC_API_KEY is not set in environment.")
    for cfg in configs:
        if not cfg.uses_cloud:
            continue
        for key in ("QUANTUMFLEX_ARCHITECT_MODEL", "QUANTUMFLEX_DEVELOPER_MODEL", "QUANTUMFLEX_QA_MODEL"):
            if cfg.env_overrides.get(key.replace("_MODEL", "_PROVIDER")) == "anthropic" and not cfg.env_overrides.get(key):
                raise ProviderConfigError(
                    f"Missing configured model ID env var '{key}' for {cfg.name}. Never hardcode Claude model IDs.",
                    provider="anthropic",
                )


def check_repo_clean_for_benchmark(workspace_root: Path) -> Tuple[bool, str]:
    """Ensures no src/ or test benchmark artifacts leaked outside isolated worktrees."""
    res = subprocess.run(["git", "status", "--porcelain"], cwd=workspace_root, capture_output=True, text=True)
    lines = res.stdout.strip().splitlines()
    leaked = [l for l in lines if "src/" in l or "tests/test_bench" in l]
    return len(leaked) == 0, "\n".join(leaked)


def _mean_std(values: Sequence[float]) -> Tuple[float, float]:
    if not values:
        return 0.0, 0.0
    mean = sum(values) / len(values)
    var = sum((x - mean) ** 2 for x in values) / len(values)
    return round(mean, 2), round(math.sqrt(var), 2)


def _task_usage_cost(records: Sequence[Dict[str, Any]], task_id: str) -> Tuple[float, int, int]:
    rows = [r for r in records if r.get("task_id") == task_id]
    cost = sum(float(r.get("cost_usd", 0.0) or 0.0) for r in rows)
    in_tok = sum(int(r.get("input_tokens", 0) or 0) for r in rows)
    out_tok = sum(int(r.get("output_tokens", 0) or 0) for r in rows)
    return round(cost, 6), in_tok, out_tok


def compute_config_summary(
    spec: EvaluationConfigSpec,
    runs_records: List[List[TaskEvaluationRecord]],
    *,
    offline_passed: bool,
    offline_details: str,
) -> ConfigMetricsSummary:
    flat = [rec for run_recs in runs_records for rec in run_recs]
    per_run_verified = [
        (sum(1 for r in r_list if r.verified_success) / len(r_list) * 100.0) if r_list else 0.0
        for r_list in runs_records
    ]
    per_run_hidden = [
        (sum(1 for r in r_list if r.hidden_tests_passed) / len(r_list) * 100.0) if r_list else 0.0
        for r_list in runs_records
    ]
    per_run_first = [
        (sum(1 for r in r_list if r.first_attempt_verified) / len(r_list) * 100.0) if r_list else 0.0
        for r_list in runs_records
    ]

    ver_mean, ver_std = _mean_std(per_run_verified)
    hid_mean, hid_std = _mean_std(per_run_hidden)
    first_mean, first_std = _mean_std(per_run_first)
    lat_mean, lat_std = _mean_std([r.duration_ms for r in flat])

    total_rej = sum(1 for r in flat if r.oracle_rejected)
    total_false_rej = sum(1 for r in flat if r.oracle_false_rejection)
    false_rej_rate = round((total_false_rej / total_rej) * 100.0, 2) if total_rej > 0 else 0.0

    total_cost = round(sum(r.cost_usd for r in flat), 6)
    verified_cnt = sum(1 for r in flat if r.verified_success)
    cost_per_verified = round(total_cost / verified_cnt, 6) if verified_cnt > 0 else None

    contam_events = sum(1 for r in flat if not r.workspace_clean)

    return ConfigMetricsSummary(
        config_name=spec.name,
        description=spec.description,
        runs_count=len(runs_records),
        total_tasks=len(flat),
        verified_success_rate_mean_pct=ver_mean,
        verified_success_rate_std_pct=ver_std,
        oracle_false_rejection_rate_pct=false_rej_rate,
        total_oracle_rejections=total_rej,
        total_oracle_false_rejections=total_false_rej,
        hidden_invariant_survival_mean_pct=hid_mean,
        hidden_invariant_survival_std_pct=hid_std,
        first_attempt_success_mean_pct=first_mean,
        first_attempt_success_std_pct=first_std,
        cost_per_verified_task_usd=cost_per_verified,
        total_cost_usd=total_cost,
        latency_mean_ms=lat_mean,
        latency_std_ms=lat_std,
        offline_recovery_passed=offline_passed,
        offline_recovery_details=offline_details,
        workspace_contamination_events=contam_events,
    )


async def run_offline_recovery_probe(
    pipeline_factory: Callable[[EvaluationConfigSpec], Tuple[AutonomousSWEPipeline, ProviderRegistry]],
    spec: EvaluationConfigSpec,
    task: TaskDefinition,
    workspace_root: Path,
) -> Tuple[bool, str]:
    """
    Executes a single task with WAN sockets hard-blocked to verify that local
    fallback recovers seamlessly without cloud reachability.
    """
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _is_loopback(addr: Any) -> bool:
        host = str(addr[0]) if isinstance(addr, tuple) else str(addr)
        return host in ("127.0.0.1", "::1", "localhost") or host.startswith("/")

    def guarded_connect(self, addr):  # noqa: ANN001
        if self.family == socket.AF_UNIX or _is_loopback(addr):
            return real_connect(self, addr)
        raise PermissionError(f"Stage5 Offline Probe blocked WAN: {addr}")

    def guarded_connect_ex(self, addr):  # noqa: ANN001
        if self.family == socket.AF_UNIX or _is_loopback(addr):
            return real_connect_ex(self, addr)
        return 13

    socket.socket.connect = guarded_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = guarded_connect_ex  # type: ignore[method-assign]
    prev_base_url = os.environ.get("ANTHROPIC_BASE_URL")
    os.environ["ANTHROPIC_BASE_URL"] = "https://203.0.113.10"
    try:
        pipeline, _registry = pipeline_factory(spec)
        rep = await pipeline.execute_task(
            task_id=f"offline-probe-{spec.name}",
            directive=task.directive,
            target_file_rel=task.target_file_rel,
            test_file_rel=task.test_file_rel,
            component_name=task.component_name,
            max_rework_attempts=2,
        )
        wt = Path(rep.worktree_path) if rep.worktree_path else None
        hid_ok = False
        if rep.commit_hash and wt and wt.exists():
            hid_ok, _, _ = run_hidden_tests_against_worktree(wt, task.hidden_test_file)
        clean, _ = check_repo_clean_for_benchmark(workspace_root)
        passed = bool(rep.fully_certified and rep.commit_hash and hid_ok and clean)
        detail = (
            f"commit={rep.commit_hash is not None}, hidden={hid_ok}, "
            f"dev_provider={rep.provider_telemetry.get('developer_provider', 'n/a')}"
        )
        return passed, detail
    except Exception as exc:  # noqa: BLE001
        return False, f"exception={exc}"
    finally:
        socket.socket.connect = real_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = real_connect_ex  # type: ignore[method-assign]
        if prev_base_url is None:
            os.environ.pop("ANTHROPIC_BASE_URL", None)
        else:
            os.environ["ANTHROPIC_BASE_URL"] = prev_base_url


async def evaluate_configuration(
    spec: EvaluationConfigSpec,
    *,
    tasks: Sequence[TaskDefinition],
    runs: int,
    workspace_root: Path,
    pipeline_factory: Callable[[EvaluationConfigSpec], Tuple[AutonomousSWEPipeline, ProviderRegistry]],
    max_budget_usd: float = 5.0,
    include_offline_probe: bool = True,
    ref_dir: Path = REF_IMPL_DIR,
    on_task_complete: Optional[Callable[[int, TaskEvaluationRecord], None]] = None,
    preloaded_records: Optional[Mapping[str, TaskEvaluationRecord]] = None,
) -> Tuple[List[List[TaskEvaluationRecord]], ConfigMetricsSummary]:
    """Runs `runs` independent trials of `tasks` for one configuration."""
    logger.info("\n" + "=" * 80)
    logger.info("EVALUATING CONFIGURATION: %s (%s)", spec.name, spec.description)
    logger.info("=" * 80)

    all_runs: List[List[TaskEvaluationRecord]] = []
    running_cost = 0.0

    for run_idx in range(1, runs + 1):
        pipeline, registry = pipeline_factory(spec)
        registry.assert_valid()
        run_recs: List[TaskEvaluationRecord] = []

        for t_idx, task in enumerate(tasks, start=1):
            task_run_id = f"{spec.name}-r{run_idx}-{task.task_id}"
            if preloaded_records and task_run_id in preloaded_records:
                rec = preloaded_records[task_run_id]
                run_recs.append(rec)
                running_cost += rec.cost_usd
                logger.info(
                    "[BENCH R%d %02d/%02d] %s (resumed): verified=%s public=%s hidden=%s (%d) commit=%s",
                    run_idx, t_idx, len(tasks), task.task_id,
                    rec.verified_success, rec.public_tests_passed, rec.hidden_tests_passed,
                    rec.hidden_tests_count, rec.commit_created,
                )
                continue

            report: SWEPipelineReport = await pipeline.execute_task(
                task_id=task_run_id,
                directive=task.directive,
                target_file_rel=task.target_file_rel,
                test_file_rel=task.test_file_rel,
                component_name=task.component_name,
                max_rework_attempts=3,
            )

            wt_path = Path(report.worktree_path) if report.worktree_path else None
            hidden_passed = False
            hidden_count = 0
            if report.commit_hash and wt_path and wt_path.exists():
                hidden_passed, hidden_count, _ = run_hidden_tests_against_worktree(
                    worktree_path=wt_path,
                    hidden_test_file=task.hidden_test_file,
                )

            clean, _ = check_repo_clean_for_benchmark(workspace_root)
            verified_success = bool(
                report.ast_guarded
                and report.oracle_prevalidated
                and report.oracle_verdict == "VALID"
                and report.tests_passed
                and report.verification_verdict.verified
                and report.commit_hash is not None
                and hidden_passed
                and clean
            )
            first_attempt_verified = verified_success and (report.rework_attempts == 0)

            audit = report.oracle_audit or {}
            oracle_rejected = bool(audit.get("reference_checked") and not audit.get("reference_passed"))
            oracle_false_rej = bool(
                oracle_rejected and report.oracle_verdict in ("AMBIGUOUS_SPEC", "REFERENCE_ERROR")
            )

            cost_usd, in_tok, out_tok = _task_usage_cost(registry.records, task_run_id)
            running_cost += cost_usd

            contract = report.to_verification_contract(
                hidden_tests_passed=hidden_passed,
                workspace_clean=clean,
            )

            rec = TaskEvaluationRecord(
                config_name=spec.name,
                run_index=run_idx,
                task_id=task_run_id,
                component_name=task.component_name,
                verified_success=verified_success,
                first_attempt_verified=first_attempt_verified,
                public_tests_passed=report.tests_passed,
                ast_guarded=report.ast_guarded,
                oracle_prevalidated=report.oracle_prevalidated,
                oracle_verdict=report.oracle_verdict,
                oracle_rejected=oracle_rejected,
                oracle_false_rejection=oracle_false_rej,
                hidden_tests_passed=hidden_passed,
                hidden_tests_count=hidden_count,
                commit_created=report.commit_hash is not None,
                commit_sha=report.commit_hash,
                rework_attempts=report.rework_attempts,
                duration_ms=report.total_duration_ms,
                cost_usd=cost_usd,
                input_tokens=in_tok,
                output_tokens=out_tok,
                workspace_clean=clean,
                verification_contract=contract,
            )
            run_recs.append(rec)
            logger.info(
                "[BENCH R%d %02d/%02d] %s (%s): verified=%s | pub=%s hid=%s (%d) | oracle=%s | ver=%s | rework=%d | %.1fs",
                run_idx, t_idx, len(tasks), task.task_id, task.component_name,
                verified_success, report.tests_passed, hidden_passed, hidden_count,
                report.oracle_verdict, report.verification_verdict.verified,
                report.rework_attempts, report.total_duration_ms / 1000.0,
            )
            if on_task_complete is not None:
                on_task_complete(run_idx, rec)

            if running_cost > max_budget_usd:
                logger.error(
                    "Cost ceiling exceeded ($%.4f > $%.2f). Aborting remaining tasks fail-closed.",
                    running_cost, max_budget_usd,
                )
                break

        all_runs.append(run_recs)
        if running_cost > max_budget_usd:
            break

    if include_offline_probe and tasks:
        offline_ok, offline_details = await run_offline_recovery_probe(
            pipeline_factory, spec, tasks[0], workspace_root
        )
    else:
        offline_ok, offline_details = True, "skipped"

    summary = compute_config_summary(
        spec,
        all_runs,
        offline_passed=offline_ok,
        offline_details=offline_details,
    )
    return all_runs, summary


def default_pipeline_factory(
    spec: EvaluationConfigSpec,
    *,
    workspace_root: Path = WORKSPACE_ROOT,
    ref_dir: Path = REF_IMPL_DIR,
    memory_dir: Optional[Path] = None,
) -> Tuple[AutonomousSWEPipeline, ProviderRegistry]:
    merged_env = dict(os.environ)
    merged_env.update(spec.env_overrides)
    cfgs = load_role_configs(merged_env)
    registry = ProviderRegistry(role_configs=cfgs)
    oracle = ReferenceOracle(reference_dir=ref_dir)
    auditor = OracleAuditor(provider_registry=registry, reference_oracle_inst=oracle)
    mem_path = (memory_dir or (workspace_root / "logs")) / f"v3_5_mem_{spec.name}.jsonl"
    audit_path = (memory_dir or (workspace_root / "logs")) / f"v3_5_audit_{spec.name}.jsonl"
    pipeline = AutonomousSWEPipeline(
        tx_manager=WorktreeTransactionManager(workspace_root=workspace_root),
        memory=SharedWorkingMemory(ledger_path=mem_path),
        reference_oracle_inst=oracle,
        provider_registry=registry,
        oracle_auditor=auditor,
        audit_log=audit_path,
        workspace_root=workspace_root,
    )
    return pipeline, registry


async def run_evaluation(
    *,
    config_names: Sequence[str] = ALL_CONFIG_NAMES,
    runs: int = 3,
    task_limit: Optional[int] = None,
    authorize_live_claude: bool = False,
    max_budget_usd: float = 5.0,
    include_offline_probe: bool = True,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    workspace_root: Path = WORKSPACE_ROOT,
    pipeline_factory: Optional[Callable[[EvaluationConfigSpec], Tuple[AutonomousSWEPipeline, ProviderRegistry]]] = None,
) -> Dict[str, Any]:
    if not verify_suite_integrity():
        raise RuntimeError("Hidden test suite integrity check failed! Aborting Stage 5 evaluation.")

    specs = [build_config_env(name) for name in config_names]
    assert_live_cloud_authorized(specs, authorize_live_claude=authorize_live_claude)

    tasks = list(BENCHMARK_TASKS[:task_limit]) if task_limit else list(BENCHMARK_TASKS)
    factory = pipeline_factory or (lambda s: default_pipeline_factory(s, workspace_root=workspace_root))

    from mcp_layer.mesh_registry import mesh_registry
    started_mesh = False
    if pipeline_factory is None:
        await mesh_registry.start()
        started_mesh = True

    t0 = time.time()
    summaries: List[Dict[str, Any]] = []
    details: Dict[str, Any] = {}
    try:
        for spec in specs:
            runs_recs, summary = await evaluate_configuration(
                spec,
                tasks=tasks,
                runs=runs,
                workspace_root=workspace_root,
                pipeline_factory=factory,
                max_budget_usd=max_budget_usd,
                include_offline_probe=include_offline_probe,
            )
            summaries.append(asdict(summary))
            details[spec.name] = {
                "summary": asdict(summary),
                "runs": [[asdict(r) for r in run_list] for run_list in runs_recs],
            }
    finally:
        if started_mesh:
            await mesh_registry.stop()

    report_payload = {
        "milestone": "QuantumFlex v3.5 Stage 5 — Controlled Hybrid Intelligence Evaluation",
        "timestamp": time.time(),
        "total_duration_sec": round(time.time() - t0, 2),
        "runs_per_config": runs,
        "tasks_per_run": len(tasks),
        "live_claude_authorized": authorize_live_claude,
        "summaries": summaries,
        "configurations": details,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report_payload, indent=2), encoding="utf-8")
    return report_payload


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="QuantumFlex v3.5 Stage 5 Controlled Hybrid Evaluation")
    p.add_argument("--configs", nargs="+", default=list(ALL_CONFIG_NAMES), choices=list(ALL_CONFIG_NAMES))
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--task-limit", type=int, default=None)
    p.add_argument("--authorize-live-claude", action="store_true", help="Required for live Anthropic API calls.")
    p.add_argument("--max-budget-usd", type=float, default=5.0)
    p.add_argument("--skip-offline-probe", action="store_true")
    p.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    return p.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        payload = asyncio.run(
            run_evaluation(
                config_names=args.configs,
                runs=args.runs,
                task_limit=args.task_limit,
                authorize_live_claude=args.authorize_live_claude,
                max_budget_usd=args.max_budget_usd,
                include_offline_probe=not args.skip_offline_probe,
                output_path=args.output,
            )
        )
    except (PermissionError, ProviderConfigError, ValueError) as exc:
        logger.error("[STAGE5-GATE] Aborted: %s", exc)
        return 2

    print("\n" + "=" * 88)
    print("QUANTUMFLEX v3.5 STAGE 5 — CONTROLLED HYBRID INTELLIGENCE EVALUATION")
    print("=" * 88)
    for s in payload["summaries"]:
        print(
            f"{s['config_name']:20s} | Verified: {s['verified_success_rate_mean_pct']:5.1f}% "
            f"(±{s['verified_success_rate_std_pct']:4.1f}%) | Hidden: {s['hidden_invariant_survival_mean_pct']:5.1f}% "
            f"| First-Attempt: {s['first_attempt_success_mean_pct']:5.1f}% | Oracle FalseRej: {s['oracle_false_rejection_rate_pct']:4.1f}% "
            f"| Cost/Verified: {s['cost_per_verified_task_usd']} | Offline: {s['offline_recovery_passed']} "
            f"| Contam: {s['workspace_contamination_events']}"
        )
    print("=" * 88)
    print(f"Telemetry written to: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
