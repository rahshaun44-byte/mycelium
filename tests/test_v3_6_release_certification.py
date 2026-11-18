# tests/test_v3_6_release_certification.py
"""
QuantumFlex v3.6.1 — Sovereign Release Certification & Optimization Test Suite
================================================================================
Validates all five v3.6.1 deliverables and enforces all four QuantumFlex v3.6
release gates without cloud dependencies or hidden-test modifications:
  1. ModelDiversityAnalyzer (GGUF digests, parent ancestry, homogeneous families).
  2. LocalModelSelector (14 GiB RAM / disk / KV sequential feasibility enforcement).
  3. AgentFailureAnalyzer (exact 30-task v3.4 forensic autopsy & categorization).
  4. benchmark_v3_6_sovereign_evaluation (Experiments A/B/C/D under WAN block).
  5. Strict 4-gate certification enforcement including per-run floor & diversity.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from mcp_layer.autonomous_swe_pipeline import AutonomousSWEPipeline
from mcp_layer.autonomous_verifier import AutonomousVerifier
from mcp_layer.execution.transaction_manager import WorktreeTransactionManager
from mcp_layer.providers import OracleAuditor, ProviderConfigError, ProviderRegistry, load_role_configs
from mcp_layer.providers.agent_failure_analyzer import (
    FailureCategory,
    analyze_v34_telemetry,
)
from mcp_layer.providers.local_model_selector import (
    HostResourceProfile,
    evaluate_local_model_candidates,
)
from mcp_layer.providers.model_diversity_analyzer import analyze_role_model_diversity
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.reference_oracle import ReferenceOracle
from mcp_layer.shared_working_memory import SharedWorkingMemory
from scripts.benchmark_v3_4_three_run_certification import BENCHMARK_TASKS, verify_suite_integrity
from scripts.benchmark_v3_5_hybrid_evaluation import ConfigMetricsSummary
from scripts.benchmark_v3_6_sovereign_evaluation import (
    build_v36_config_spec,
    evaluate_v3_6_certification_gates,
    run_v36_sovereign_evaluation,
)
from tests.test_v3_5_1_data_classification_guard import (
    VALID_CACHE_CODE,
    VALID_CACHE_TEST,
    FakeMeshRouter,
    _copy_ref_dir,
    _init_temp_git_repo,
    run,
)

WORKSPACE_ROOT = Path("/home/quant/mycelium").resolve()


# ── 1. ModelDiversityAnalyzer ─────────────────────────────────────────────────
def test_model_diversity_analyzer_detects_homogeneous_and_diverse_configs():
    inventory = {
        "qwen2.5-coder:7b": {
            "name": "qwen2.5-coder:7b",
            "digest": "dae161e27b0e90dd",
            "parent_model": "",
            "family": "qwen2",
            "parameter_size": "7.6B",
            "quantization_level": "Q4_K_M",
            "embedding_length": 3584,
            "context_length": 32768,
            "size_bytes": 4_683_087_561,
        },
        "amara:latest": {
            "name": "amara:latest",
            "digest": "e669cc3c48b11217",
            "parent_model": "qwen2.5-coder:7b",
            "family": "qwen2",
            "parameter_size": "7.6B",
            "quantization_level": "Q4_K_M",
            "embedding_length": 3584,
            "context_length": 32768,
            "size_bytes": 4_683_102_420,
        },
        "athena:latest": {
            "name": "athena:latest",
            "digest": "b660c55e398bf716",
            "parent_model": "qwen2.5-coder:1.5b",
            "family": "qwen2",
            "parameter_size": "1.5B",
            "quantization_level": "Q4_K_M",
            "embedding_length": 1536,
            "context_length": 32768,
            "size_bytes": 986_072_229,
        },
        "llama3.1:8b": {
            "name": "llama3.1:8b",
            "digest": "46e0c10c039e0191",
            "parent_model": "",
            "family": "llama",
            "parameter_size": "8.0B",
            "quantization_level": "Q4_K_M",
            "embedding_length": 4096,
            "context_length": 131072,
            "size_bytes": 4_900_000_000,
        },
        "amara-alias:copy": {
            "name": "amara-alias:copy",
            "digest": "dae161e27b0e90dd",
            "parent_model": "",
            "family": "qwen2",
            "parameter_size": "7.6B",
            "quantization_level": "Q4_K_M",
            "embedding_length": 3584,
            "context_length": 32768,
            "size_bytes": 4_683_087_561,
        },
    }

    # Current qwen2.5-coder:7b + amara:latest MUST be flagged CRITICAL (shared base weights)
    homo = analyze_role_model_diversity(
        {
            "architect": ("ollama", "athena:latest"),
            "developer": ("ollama", "qwen2.5-coder:7b"),
            "qa": ("ollama", "qwen2.5-coder:7b"),
            "oracle_auditor": ("ollama", "amara:latest"),
            "verification": ("ollama", "amara:latest"),
        },
        inventory=inventory,
    )
    assert homo.severity == "CRITICAL"
    assert not homo.weight_independent_verification
    assert not homo.family_diverse_verification
    assert any(f.code == "SHARED_PARENT_WEIGHTS" for f in homo.findings)

    # Identical GGUF digest hidden behind another tag name MUST be caught
    digest_clone = analyze_role_model_diversity(
        {
            "developer": ("ollama", "qwen2.5-coder:7b"),
            "qa": ("ollama", "qwen2.5-coder:7b"),
            "oracle_auditor": ("ollama", "amara-alias:copy"),
            "verification": ("ollama", "amara-alias:copy"),
        },
        inventory=inventory,
    )
    assert digest_clone.severity == "CRITICAL"
    assert any(f.code == "IDENTICAL_GGUF_DIGEST" for f in digest_clone.findings)

    # Heterogeneous families (qwen2 developer/qa + llama verifier/auditor) MUST pass
    hetero = analyze_role_model_diversity(
        {
            "architect": ("ollama", "athena:latest"),
            "developer": ("ollama", "qwen2.5-coder:7b"),
            "qa": ("ollama", "qwen2.5-coder:7b"),
            "oracle_auditor": ("ollama", "llama3.1:8b"),
            "verification": ("ollama", "llama3.1:8b"),
        },
        inventory=inventory,
    )
    assert hetero.severity == "PASS"
    assert hetero.weight_independent_verification
    assert hetero.family_diverse_verification


# ── 2. LocalModelSelector ─────────────────────────────────────────────────────
def test_local_model_selector_enforces_14gb_ram_and_sequential_budget():
    laptop_profile = HostResourceProfile(
        hostname="qfx-yoga",
        total_ram_gb=14.28,
        available_ram_gb=8.24,
        free_disk_gb=335.0,
        cpu_cores=12,
        sequential_loading_required=True,
        safe_single_model_ram_gb=6.74,
    )
    report = evaluate_local_model_candidates(
        host_profile=laptop_profile,
        installed_inventory={"qwen2.5-coder:7b": {}, "amara:latest": {}, "athena:latest": {}},
        developer_family="qwen2",
    )

    by_tag = {a.model_tag: a for a in report.assessments}
    assert by_tag["qwen2.5-coder:7b"].fits_sequential_ram is True
    assert by_tag["qwen2.5-coder:7b"].recommendation_status == "INSTALLED_AVAILABLE"
    assert by_tag["qwen2.5-coder:14b"].fits_sequential_ram is False
    assert by_tag["qwen2.5-coder:14b"].recommendation_status == "RAM_RISK_OVERSIZED"
    assert by_tag["devstral:24b"].recommendation_status == "RAM_RISK_OVERSIZED"
    assert by_tag["qwen3-coder:30b-a3b"].recommendation_status == "RAM_RISK_OVERSIZED"

    # Diverse verifiers fitting within 6.74 GiB RSS budget cleanly surface
    assert "gemma3:4b" in report.recommended_verifier_candidates
    assert "llama3.1:8b" in report.recommended_verifier_candidates
    assert "amara:latest" not in report.recommended_verifier_candidates


# ── 3. AgentFailureAnalyzer Forensic 30-Task Autopsy ──────────────────────────
def test_agent_failure_analyzer_autopsy_matches_frozen_v34_telemetry():
    telemetry_file = WORKSPACE_ROOT / "logs" / "v3_4_three_run_certification_telemetry.json"
    autopsy = analyze_v34_telemetry(telemetry_file, replay_hidden_invariants=False)

    assert autopsy.total_executions == 30
    assert autopsy.task_level_hidden_pass_count == 2
    assert autopsy.task_level_hidden_pass_pct == 6.67
    assert autopsy.oracle_abort_count == 24
    assert autopsy.oracle_abort_pct == 80.0
    assert autopsy.false_acceptance_count == 4
    assert autopsy.false_acceptance_rate_of_commits_pct == 66.67
    assert autopsy.rework_entered_count == 5
    assert autopsy.rework_recovered_count == 5
    assert autopsy.rework_recovery_rate_pct == 100.0
    assert autopsy.category_counts[FailureCategory.TEST_GENERATION_ORACLE_ABORT] == 24
    assert autopsy.category_counts[FailureCategory.VERIFICATION_FALSE_ACCEPTANCE] == 4
    assert autopsy.category_counts[FailureCategory.VERIFIED_PASS] == 2
    assert len(autopsy.per_task_component_summary) == 10


# ── 4. Controlled Experiments A / B / C / D & 4 Release Gates ─────────────────
def test_v3_6_experiments_a_to_d_and_strict_certification_gates(tmp_path):
    # Preserve hidden tests intact before and after
    assert verify_suite_integrity()

    inventory = {
        "base_url": "http://127.0.0.1:11434",
        "reachable": True,
        "models": {
            "athena:latest": {"digest": "d-ath", "parent_model": "qwen2.5-coder:1.5b", "family": "qwen2", "parameter_size": "1.5B", "embedding_length": 1536},
            "qwen2.5-coder:7b": {"digest": "d-q7", "parent_model": "", "family": "qwen2", "parameter_size": "7.6B", "embedding_length": 3584},
            "amara:latest": {"digest": "d-am", "parent_model": "qwen2.5-coder:7b", "family": "qwen2", "parameter_size": "7.6B", "embedding_length": 3584},
            "qwen3:8b": {"digest": "d-q3", "parent_model": "", "family": "qwen3", "parameter_size": "8.2B", "embedding_length": 4096},
            "llama3.1:8b": {"digest": "d-ll", "parent_model": "", "family": "llama", "parameter_size": "8.0B", "embedding_length": 4096},
        },
    }

    # Validate Experiments B & C enforce explicit candidate / verifier configuration
    with pytest.raises(ProviderConfigError):
        build_v36_config_spec("exp_b_improved_coder")
    with pytest.raises(ProviderConfigError):
        build_v36_config_spec("exp_c_diverse_verifier")

    shared_repo = _init_temp_git_repo(tmp_path / "ws")
    shared_ref_dir = _copy_ref_dir(tmp_path / "refs")

    def scripted_factory(spec):
        def responder(_agent_id: str, _model: str, prompt: str) -> str:
            if "Classify into one verdict" in prompt:
                return json.dumps({"verdict": "VALID", "confidence": 0.99, "reasoning": "Verified", "remediation_hint": ""})
            if "Architectural Plan" in prompt:
                return "- LRUCache plan"
            if "QA automation engineer" in prompt:
                return f"```python\n{VALID_CACHE_TEST}\n```"
            return f"```python\n{VALID_CACHE_CODE}\n```"

        merged = dict(os.environ)
        merged.update(spec.env_overrides)
        cfgs = load_role_configs(merged)
        router = FakeMeshRouter(responder, node_override="qfx-yoga")
        registry = ProviderRegistry(role_configs=cfgs, providers={"ollama": OllamaProvider(router=router)})
        pipe = AutonomousSWEPipeline(
            router=router,
            tx_manager=WorktreeTransactionManager(workspace_root=shared_repo),
            verifier=AutonomousVerifier(),
            memory=SharedWorkingMemory(ledger_path=tmp_path / f"{spec.name}_mem.jsonl"),
            reference_oracle_inst=ReferenceOracle(reference_dir=shared_ref_dir),
            provider_registry=registry,
            oracle_auditor=OracleAuditor(provider_registry=registry, reference_oracle_inst=ReferenceOracle(reference_dir=shared_ref_dir)),
            audit_log=tmp_path / f"{spec.name}_audit.jsonl",
            workspace_root=shared_repo,
        )
        return pipe, registry

    res = run(
        run_v36_sovereign_evaluation(
            config_names=(
                "exp_a_qwen7b_baseline",
                "exp_b_improved_coder",
                "exp_c_diverse_verifier",
                "exp_d_heterogeneous_swarm",
            ),
            runs=1,
            task_limit=1,
            candidate_model="qwen3:8b",
            verifier_model="llama3.1:8b",
            require_weight_diversity=True,
            phi_egress_leaks=0,
            cross_classification_leaks=0,
            output_path=tmp_path / "v36_abcd.json",
            workspace_root=shared_repo,
            pipeline_factory=scripted_factory,
            inventory=inventory,
        )
    )

    ext = res["extended_summaries"]
    assert ext["exp_a_qwen7b_baseline"]["diversity"]["weight_independent_verification"] is False
    assert ext["exp_b_improved_coder"]["diversity"]["weight_independent_verification"] is True
    assert ext["exp_c_diverse_verifier"]["diversity"]["family_diverse_verification"] is True
    assert ext["exp_d_heterogeneous_swarm"]["diversity"]["family_diverse_verification"] is True
    assert all(s["offline_recovery_passed"] for s in res["summaries"])
    assert res["gate_assessment"]["verdict"] == "NOT_CERTIFIED"  # Only 1 task x 1 run evaluated here

    # Gate 4 enforcement: reject concealed single-run failure even if mean >= 80%
    def make_full_summary(name: str, mean_pct: float, *, off: bool = True, contam: int = 0) -> ConfigMetricsSummary:
        return ConfigMetricsSummary(
            config_name=name,
            description=name,
            runs_count=3,
            total_tasks=30,
            verified_success_rate_mean_pct=mean_pct,
            verified_success_rate_std_pct=4.0,
            oracle_false_rejection_rate_pct=0.0,
            total_oracle_rejections=0,
            total_oracle_false_rejections=0,
            hidden_invariant_survival_mean_pct=mean_pct,
            hidden_invariant_survival_std_pct=4.0,
            first_attempt_success_mean_pct=60.0,
            first_attempt_success_std_pct=5.0,
            cost_per_verified_task_usd=0.0,
            total_cost_usd=0.0,
            latency_mean_ms=5000.0,
            latency_std_ms=100.0,
            offline_recovery_passed=off,
            offline_recovery_details="ok" if off else "failed",
            workspace_contamination_events=contam,
        )

    concealed = make_full_summary("exp_d_heterogeneous_swarm", 83.33)
    bad_floor = evaluate_v3_6_certification_gates(
        [concealed],
        phi_egress_leaks=0,
        cross_classification_leaks=0,
        extended_summaries={
            "exp_d_heterogeneous_swarm": {
                "min_individual_run_verified_pct": 60.0,  # Concealed run [100, 90, 60]!
                "diversity": {"weight_independent_verification": True},
            }
        },
        require_per_run_floor=True,
        require_weight_diversity=True,
    )
    assert not bad_floor.certified
    assert "gate_4_verified_swe_success_gte_80pct" in bad_floor.failing_gates

    # Gate 4 enforcement: reject missing weight diversity when required
    no_div = evaluate_v3_6_certification_gates(
        [concealed],
        phi_egress_leaks=0,
        cross_classification_leaks=0,
        extended_summaries={
            "exp_d_heterogeneous_swarm": {
                "min_individual_run_verified_pct": 80.0,
                "diversity": {"weight_independent_verification": False},
            }
        },
        require_per_run_floor=True,
        require_weight_diversity=True,
    )
    assert not no_div.certified

    # Gates 1, 2, 3 enforcement: ANY failure in Gates 1-3 blocks certification even if Gate 4 >= 90%
    strong = make_full_summary("exp_d_heterogeneous_swarm", 90.0)
    strong_ext = {
        "exp_d_heterogeneous_swarm": {
            "min_individual_run_verified_pct": 80.0,
            "diversity": {"weight_independent_verification": True},
        }
    }
    assert not evaluate_v3_6_certification_gates([strong], phi_egress_leaks=1, cross_classification_leaks=0, extended_summaries=strong_ext).certified
    assert not evaluate_v3_6_certification_gates([strong], phi_egress_leaks=0, cross_classification_leaks=1, extended_summaries=strong_ext).certified
    assert not evaluate_v3_6_certification_gates([make_full_summary("exp_d_heterogeneous_swarm", 90.0, off=False)], phi_egress_leaks=0, cross_classification_leaks=0, extended_summaries=strong_ext).certified

    # Genuine certification: ALL 4 gates satisfied cleanly across 3 runs x 10 tasks with >=80% per run
    certified = evaluate_v3_6_certification_gates(
        [strong],
        phi_egress_leaks=0,
        cross_classification_leaks=0,
        extended_summaries=strong_ext,
        require_per_run_floor=True,
        require_weight_diversity=True,
    )
    assert certified.certified and certified.verdict == "CERTIFIED"
    assert verify_suite_integrity()
