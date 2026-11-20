# mcp_layer/providers/local_model_selector.py
"""
QuantumFlex v3.6.1 — Hardware-Aware Sovereign Local Model Selector
==================================================================
Evaluates and selects local Ollama models strictly from hardware constraints
(total/available RAM, KV-cache footprint, CPU/iGPU contention, sequential vs
concurrent loading) and measured engineering performance + family diversity.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from mcp_layer.providers.model_diversity_analyzer import fetch_ollama_inventory


@dataclass(frozen=True)
class HostResourceProfile:
    hostname: str
    total_ram_gb: float
    available_ram_gb: float
    free_disk_gb: float
    cpu_cores: int
    sequential_loading_required: bool
    safe_single_model_ram_gb: float


@dataclass(frozen=True)
class CandidateModelSpec:
    model_tag: str
    family: str
    parameter_size_b: float
    quantization: str
    weight_size_gb: float
    kv_cache_32k_gb: float
    context_length: int
    intended_roles: Tuple[str, ...]
    notes: str = ""

    @property
    def peak_rss_gb(self) -> float:
        return round(self.weight_size_gb + self.kv_cache_32k_gb + 0.6, 2)


from typing import Tuple


# Measured/estimated memory footprints at Q4_K_M / Q4_0 with 16k-32k context
LOCAL_MODEL_CANDIDATE_CATALOG: Tuple[CandidateModelSpec, ...] = (
    CandidateModelSpec(
        model_tag="qwen2.5-coder:7b",
        family="qwen2",
        parameter_size_b=7.6,
        quantization="Q4_K_M",
        weight_size_gb=4.68,
        kv_cache_32k_gb=0.9,
        context_length=32768,
        intended_roles=("developer", "qa_generator"),
        notes="Installed baseline on qfx-yoga; historical v3.4 hidden survival 6.67%.",
    ),
    CandidateModelSpec(
        model_tag="amara:latest",
        family="qwen2",
        parameter_size_b=7.6,
        quantization="Q4_K_M",
        weight_size_gb=4.68,
        kv_cache_32k_gb=0.9,
        context_length=32768,
        intended_roles=("oracle_auditor", "verification"),
        notes="Installed modelfile fork of qwen2.5-coder:7b (same base weights).",
    ),
    CandidateModelSpec(
        model_tag="athena:latest",
        family="qwen2",
        parameter_size_b=1.5,
        quantization="Q4_K_M",
        weight_size_gb=0.99,
        kv_cache_32k_gb=0.4,
        context_length=32768,
        intended_roles=("architect",),
        notes="Installed lightweight planner forked from qwen2.5-coder:1.5b.",
    ),
    CandidateModelSpec(
        model_tag="qwen2.5-coder:14b",
        family="qwen2",
        parameter_size_b=14.8,
        quantization="Q4_K_M",
        weight_size_gb=9.0,
        kv_cache_32k_gb=1.6,
        context_length=32768,
        intended_roles=("developer", "qa_generator"),
        notes="Stronger coding capacity (~11.2 GiB RSS); tight/risky on 14 GiB laptop RAM under desktop load.",
    ),
    CandidateModelSpec(
        model_tag="qwen3-coder:30b-a3b",
        family="qwen3moe",
        parameter_size_b=30.0,
        quantization="Q4_K_M",
        weight_size_gb=18.6,
        kv_cache_32k_gb=1.8,
        context_length=32768,
        intended_roles=("developer",),
        notes="MoE strong coder, exceeds 14 GiB qfx-yoga RAM cleanly; requires >=24-32 GiB workstation node.",
    ),
    CandidateModelSpec(
        model_tag="qwen3:8b",
        family="qwen3",
        parameter_size_b=8.2,
        quantization="Q4_K_M",
        weight_size_gb=5.2,
        kv_cache_32k_gb=1.1,
        context_length=32768,
        intended_roles=("architect", "developer", "qa_generator"),
        notes="Distinct Qwen3 generation fitting 14 GiB sequential mode (~6.9 GiB RSS).",
    ),
    CandidateModelSpec(
        model_tag="devstral:24b",
        family="mistral",
        parameter_size_b=24.0,
        quantization="Q4_K_M",
        weight_size_gb=14.3,
        kv_cache_32k_gb=1.8,
        context_length=32768,
        intended_roles=("developer", "oracle_auditor"),
        notes="Strong agentic repo coder (Mistral family), exceeds 14 GiB qfx-yoga RAM; needs >=24 GiB RAM.",
    ),
    CandidateModelSpec(
        model_tag="gemma3:4b",
        family="gemma3",
        parameter_size_b=4.3,
        quantization="Q4_K_M",
        weight_size_gb=3.3,
        kv_cache_32k_gb=0.6,
        context_length=32768,
        intended_roles=("oracle_auditor", "verification"),
        notes="Weight- and architecture-diverse verifier candidate (Gemma3 family) fitting comfortably in 14 GiB RAM.",
    ),
    CandidateModelSpec(
        model_tag="phi4:14b",
        family="phi3",
        parameter_size_b=14.7,
        quantization="Q4_K_M",
        weight_size_gb=9.1,
        kv_cache_32k_gb=1.5,
        context_length=16384,
        intended_roles=("oracle_auditor", "verification"),
        notes="Microsoft Phi-4 family diverse verifier (~11.2 GiB RSS); borderline on 14 GiB laptop RAM.",
    ),
    CandidateModelSpec(
        model_tag="llama3.1:8b",
        family="llama",
        parameter_size_b=8.0,
        quantization="Q4_K_M",
        weight_size_gb=4.9,
        kv_cache_32k_gb=1.0,
        context_length=131072,
        intended_roles=("oracle_auditor", "verification", "architect"),
        notes="Meta Llama family weight-diverse verifier/architect fitting 14 GiB sequential mode (~6.5 GiB RSS).",
    ),
)


def probe_host_resources(workspace_path: Path = Path("/home/quant/mycelium")) -> HostResourceProfile:
    """Reads live RAM, CPU, and disk budget on Linux."""
    mem_total_kb = 0
    mem_avail_kb = 0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                mem_total_kb = int(line.split()[1])
            elif line.startswith("MemAvailable:"):
                mem_avail_kb = int(line.split()[1])
    except Exception:
        pass

    total_gb = round(mem_total_kb / (1024 * 1024), 2) if mem_total_kb else 14.0
    avail_gb = round(mem_avail_kb / (1024 * 1024), 2) if mem_avail_kb else 8.0
    disk = shutil.disk_usage(workspace_path if workspace_path.exists() else Path("/"))
    free_disk_gb = round(disk.free / (1024**3), 2)
    cores = os.cpu_count() or 1
    sequential_only = total_gb <= 24.0
    # Leave >= 2.5 GiB headroom (or 25% of total) for OS + pytest sandboxes + IDE/Ollama runner
    safe_ceiling = round(max(1.5, min(avail_gb - 1.5, total_gb * 0.65)), 2)

    return HostResourceProfile(
        hostname=os.uname().nodename,
        total_ram_gb=total_gb,
        available_ram_gb=avail_gb,
        free_disk_gb=free_disk_gb,
        cpu_cores=cores,
        sequential_loading_required=sequential_only,
        safe_single_model_ram_gb=safe_ceiling,
    )


@dataclass(frozen=True)
class ModelAssessment:
    model_tag: str
    family: str
    parameter_size_b: float
    peak_rss_gb: float
    installed: bool
    fits_sequential_ram: bool
    fits_disk: bool
    diverse_from_developer_family: bool
    measured_hidden_success_pct: Optional[float]
    recommendation_status: str  # INSTALLED_BASELINE | FEASIBLE_CANDIDATE | RAM_RISK_OVERSIZED
    reason: str


@dataclass
class SelectionReport:
    host_profile: HostResourceProfile
    developer_family: str
    assessments: List[ModelAssessment]
    recommended_sequential_policy: str
    recommended_verifier_candidates: List[str]
    recommended_coder_candidates: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "host_profile": asdict(self.host_profile),
            "developer_family": self.developer_family,
            "recommended_sequential_policy": self.recommended_sequential_policy,
            "recommended_coder_candidates": self.recommended_coder_candidates,
            "recommended_verifier_candidates": self.recommended_verifier_candidates,
            "assessments": [asdict(a) for a in self.assessments],
        }


def evaluate_local_model_candidates(
    *,
    host_profile: Optional[HostResourceProfile] = None,
    installed_inventory: Optional[Mapping[str, Mapping[str, Any]]] = None,
    measured_scores: Optional[Mapping[str, float]] = None,
    developer_family: str = "qwen2",
    catalog: Sequence[CandidateModelSpec] = LOCAL_MODEL_CANDIDATE_CATALOG,
) -> SelectionReport:
    host = host_profile or probe_host_resources()
    if installed_inventory is not None:
        inv = installed_inventory
    else:
        try:
            inv = fetch_ollama_inventory()
        except Exception:
            inv = {}

    scores = dict(measured_scores or {})
    assessments: List[ModelAssessment] = []
    coder_cands: List[str] = []
    verifier_cands: List[str] = []

    for spec in catalog:
        is_inst = spec.model_tag in inv
        fits_ram = spec.peak_rss_gb <= host.safe_single_model_ram_gb
        fits_disk = (spec.weight_size_gb * 1.2) <= host.free_disk_gb
        diverse = spec.family.lower() != developer_family.lower()
        score = scores.get(spec.model_tag)

        if not fits_ram or not fits_disk:
            status = "RAM_RISK_OVERSIZED"
            reason = (
                f"Estimated peak RSS {spec.peak_rss_gb:.1f} GiB exceeds safe single-model budget "
                f"{host.safe_single_model_ram_gb:.1f} GiB on {host.hostname} ({host.total_ram_gb:.1f} GiB RAM)."
            )
        elif is_inst:
            status = "INSTALLED_AVAILABLE"
            reason = f"Installed locally; fits {host.safe_single_model_ram_gb:.1f} GiB RSS budget ({spec.notes})"
        else:
            status = "FEASIBLE_CANDIDATE"
            reason = f"Fits sequential {host.safe_single_model_ram_gb:.1f} GiB RAM budget; not yet installed ({spec.notes})"

        if fits_ram and fits_disk:
            if "developer" in spec.intended_roles:
                coder_cands.append(spec.model_tag)
            if ("oracle_auditor" in spec.intended_roles or "verification" in spec.intended_roles) and diverse:
                verifier_cands.append(spec.model_tag)

        assessments.append(
            ModelAssessment(
                model_tag=spec.model_tag,
                family=spec.family,
                parameter_size_b=spec.parameter_size_b,
                peak_rss_gb=spec.peak_rss_gb,
                installed=is_inst,
                fits_sequential_ram=fits_ram,
                fits_disk=fits_disk,
                diverse_from_developer_family=diverse,
                measured_hidden_success_pct=score,
                recommendation_status=status,
                reason=reason,
            )
        )

    seq_policy = (
        f"OLLAMA_MAX_LOADED_MODELS=1 sequential role scheduling required on {host.hostname} "
        f"({host.total_ram_gb:.1f} GiB RAM); safe peak model budget <= {host.safe_single_model_ram_gb:.1f} GiB."
        if host.sequential_loading_required
        else f"Concurrent loading permissible within {host.safe_single_model_ram_gb:.1f} GiB budget."
    )

    return SelectionReport(
        host_profile=host,
        developer_family=developer_family,
        assessments=assessments,
        recommended_sequential_policy=seq_policy,
        recommended_coder_candidates=coder_cands,
        recommended_verifier_candidates=verifier_cands,
    )


if __name__ == "__main__":
    rep = evaluate_local_model_candidates()
    print(json.dumps(rep.to_dict(), indent=2))
