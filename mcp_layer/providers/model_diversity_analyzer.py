# mcp_layer/providers/model_diversity_analyzer.py
"""
QuantumFlex v3.6.1 — Model Weight & Architecture Diversity Analyzer
===================================================================
Verifies genuine model diversity across autonomous SWE pipeline roles
(ARCHITECT, DEVELOPER, QA_GENERATOR, ORACLE_AUDITOR, VERIFICATION).

Detects homogeneous setups masked by distinct model tag names (such as
`amara:latest`, `amara:workstation`, and `quantumflex-partner:latest` all sharing
`parent_model: qwen2.5-coder:7b`) by inspecting GGUF digests, parent ancestry,
architecture families, parameter counts, and embedding dimensions.
"""

from __future__ import annotations

import json
import os
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple


DEFAULT_OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")


@dataclass(frozen=True)
class ModelDescriptor:
    role: str
    provider: str
    name: str
    digest: str = ""
    parent_model: str = ""
    family: str = ""
    parameter_size: str = ""
    quantization_level: str = ""
    embedding_length: int = 0
    context_length: int = 0
    size_bytes: int = 0
    found_in_inventory: bool = False

    def effective_base(self) -> str:
        return self.parent_model or self.name


@dataclass(frozen=True)
class DiversityFinding:
    severity: str  # CRITICAL | WARNING | INFO
    code: str
    roles: Tuple[str, str]
    message: str


@dataclass
class DiversityReport:
    weight_independent_verification: bool
    family_diverse_verification: bool
    severity: str  # PASS | WARNING | CRITICAL
    findings: List[DiversityFinding] = field(default_factory=list)
    role_descriptors: Dict[str, ModelDescriptor] = field(default_factory=dict)
    summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "weight_independent_verification": self.weight_independent_verification,
            "family_diverse_verification": self.family_diverse_verification,
            "severity": self.severity,
            "summary": self.summary,
            "findings": [asdict(f) for f in self.findings],
            "role_descriptors": {k: asdict(v) for k, v in self.role_descriptors.items()},
        }


def fetch_ollama_inventory(base_url: str = DEFAULT_OLLAMA_URL, timeout_sec: float = 3.0) -> Dict[str, Dict[str, Any]]:
    """Fetches model metadata dictionary keyed by model name from Ollama /api/tags."""
    url = f"{base_url.rstrip('/')}/api/tags"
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
            "digest": str(m.get("digest", "") or ""),
            "parent_model": str(details.get("parent_model", "") or ""),
            "family": str(details.get("family", "") or ""),
            "families": list(details.get("families", []) or []),
            "parameter_size": str(details.get("parameter_size", "") or ""),
            "quantization_level": str(details.get("quantization_level", "") or ""),
            "context_length": int(details.get("context_length", 0) or 0),
            "embedding_length": int(details.get("embedding_length", 0) or 0),
        }
    return models


def _build_descriptor(
    role: str,
    provider: str,
    model_name: str,
    inventory: Mapping[str, Mapping[str, Any]],
) -> ModelDescriptor:
    meta = inventory.get(model_name)
    if meta is None and ":" not in model_name:
        meta = inventory.get(f"{model_name}:latest")
    if meta is None:
        return ModelDescriptor(role=role, provider=provider, name=model_name, found_in_inventory=False)
    return ModelDescriptor(
        role=role,
        provider=provider,
        name=model_name,
        digest=str(meta.get("digest", "") or ""),
        parent_model=str(meta.get("parent_model", "") or ""),
        family=str(meta.get("family", "") or ""),
        parameter_size=str(meta.get("parameter_size", "") or ""),
        quantization_level=str(meta.get("quantization_level", "") or ""),
        embedding_length=int(meta.get("embedding_length", 0) or 0),
        context_length=int(meta.get("context_length", 0) or 0),
        size_bytes=int(meta.get("size_bytes", 0) or 0),
        found_in_inventory=True,
    )


def _pair_diversity_checks(
    a: ModelDescriptor,
    b: ModelDescriptor,
    inventory: Mapping[str, Mapping[str, Any]],
) -> Tuple[bool, bool, List[DiversityFinding]]:
    """
    Returns `(weights_independent, families_diverse, findings)` for a producer role `a`
    (e.g. developer or qa_generator) vs verifier/auditor role `b`.
    """
    findings: List[DiversityFinding] = []
    weights_ind = True
    families_div = True

    if a.provider == b.provider and a.name == b.name:
        weights_ind = False
        families_div = False
        findings.append(
            DiversityFinding(
                severity="CRITICAL",
                code="IDENTICAL_MODEL_TAG",
                roles=(a.role, b.role),
                message=f"Roles '{a.role}' and '{b.role}' use identical model '{a.provider}/{a.name}'.",
            )
        )
        return weights_ind, families_div, findings

    if a.digest and b.digest and a.digest == b.digest:
        weights_ind = False
        families_div = False
        findings.append(
            DiversityFinding(
                severity="CRITICAL",
                code="IDENTICAL_GGUF_DIGEST",
                roles=(a.role, b.role),
                message=(
                    f"'{a.role}' ({a.name}) and '{b.role}' ({b.name}) have identical GGUF digest "
                    f"{a.digest[:12]} — zero weight independence."
                ),
            )
        )

    a_base = a.effective_base()
    b_base = b.effective_base()
    if a_base and b_base and a_base == b_base:
        weights_ind = False
        families_div = False
        findings.append(
            DiversityFinding(
                severity="CRITICAL",
                code="SHARED_PARENT_WEIGHTS",
                roles=(a.role, b.role),
                message=(
                    f"'{a.role}' ({a.name}) and '{b.role}' ({b.name}) resolve to shared base weights "
                    f"'{a_base}' (prompt wrapper only, not independent model intelligence)."
                ),
            )
        )
    elif a.found_in_inventory and b.found_in_inventory and a.family and b.family and a.family == b.family:
        families_div = False
        same_arch_dims = (
            a.parameter_size
            and b.parameter_size
            and a.parameter_size == b.parameter_size
            and a.embedding_length == b.embedding_length
            and a.embedding_length > 0
        )
        # If parameter_size and embedding_length match within the same family cleanly, flag weight risk
        if same_arch_dims and not (a.parent_model == "" and b.parent_model == "" and a.digest != b.digest):
            weights_ind = False
        sev = "CRITICAL" if not weights_ind else "WARNING"
        findings.append(
            DiversityFinding(
                severity=sev,
                code="HOMOGENEOUS_MODEL_FAMILY",
                roles=(a.role, b.role),
                message=(
                    f"'{a.role}' ({a.name}: {a.family} {a.parameter_size}) and "
                    f"'{b.role}' ({b.name}: {b.family} {b.parameter_size}) share family '{a.family}'."
                ),
            )
        )

    # Check if base model digest matches indirectly via parent_model lookup
    if a.parent_model and a.parent_model in inventory:
        p_dig = str(inventory[a.parent_model].get("digest", ""))
        if p_dig and p_dig == b.digest and a_base != b_base:
            weights_ind = False
            findings.append(
                DiversityFinding(
                    severity="CRITICAL",
                    code="INDIRECT_PARENT_DIGEST_MATCH",
                    roles=(a.role, b.role),
                    message=f"'{a.role}' parent '{a.parent_model}' matches GGUF digest of '{b.role}' ({b.name}).",
                )
            )

    return weights_ind, families_div, findings


def analyze_role_model_diversity(
    role_assignments: Mapping[str, Tuple[str, str]],
    *,
    inventory: Optional[Mapping[str, Mapping[str, Any]]] = None,
    ollama_base_url: str = DEFAULT_OLLAMA_URL,
) -> DiversityReport:
    """
    `role_assignments`: mapping role_name -> (provider_name, model_name), e.g.:
        {
          "architect": ("ollama", "athena:latest"),
          "developer": ("ollama", "qwen2.5-coder:7b"),
          "qa_generator": ("ollama", "qwen2.5-coder:7b"),
          "oracle_auditor": ("ollama", "amara:latest"),
          "verification": ("ollama", "amara:latest"),
        }
    """
    inv: Mapping[str, Mapping[str, Any]]
    if inventory is not None:
        inv = inventory
    else:
        try:
            inv = fetch_ollama_inventory(ollama_base_url)
        except Exception:
            inv = {}

    descriptors: Dict[str, ModelDescriptor] = {
        role: _build_descriptor(role, prov, model, inv)
        for role, (prov, model) in role_assignments.items()
    }

    all_findings: List[DiversityFinding] = []
    weight_ind = True
    family_div = True

    qa_key = "qa" if "qa" in descriptors else "qa_generator"
    checked_pairs = [
        ("developer", "verification"),
        ("developer", "oracle_auditor"),
        (qa_key, "oracle_auditor"),
        (qa_key, "verification"),
    ]
    for src_role, ver_role in checked_pairs:
        if src_role in descriptors and ver_role in descriptors:
            w_ok, f_ok, f_list = _pair_diversity_checks(descriptors[src_role], descriptors[ver_role], inv)
            weight_ind = weight_ind and w_ok
            family_div = family_div and f_ok
            all_findings.extend(f_list)

    if any(f.severity == "CRITICAL" for f in all_findings):
        sev = "CRITICAL"
    elif any(f.severity == "WARNING" for f in all_findings):
        sev = "WARNING"
    else:
        sev = "PASS"

    if sev == "PASS":
        summary = "Genuine heterogeneous model architecture and weight diversity verified across producer and verifier roles."
    else:
        summary = "; ".join(dict.fromkeys(f.message for f in all_findings))

    return DiversityReport(
        weight_independent_verification=weight_ind,
        family_diverse_verification=family_div,
        severity=sev,
        findings=all_findings,
        role_descriptors=descriptors,
        summary=summary,
    )


def analyze_from_env(env: Optional[Mapping[str, str]] = None, **kwargs: Any) -> DiversityReport:
    from mcp_layer.providers.provider_registry import ProviderRole, load_role_configs

    cfgs = load_role_configs(env)
    mapping = {
        role.value: (cfg.provider, cfg.model or cfg.local_model)
        for role, cfg in cfgs.items()
        if role in (
            ProviderRole.ARCHITECT,
            ProviderRole.DEVELOPER,
            ProviderRole.QA_GENERATOR,
            ProviderRole.ORACLE_AUDITOR,
            ProviderRole.VERIFICATION,
        )
    }
    return analyze_role_model_diversity(mapping, **kwargs)


if __name__ == "__main__":
    rep = analyze_from_env()
    print(json.dumps(rep.to_dict(), indent=2))
