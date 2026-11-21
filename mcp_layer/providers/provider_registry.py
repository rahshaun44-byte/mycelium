# mcp_layer/providers/provider_registry.py
"""
Role-based provider resolution, local fallback, and fabric invariants.

Configuration (environment):
    QUANTUMFLEX_<ROLE>_PROVIDER   anthropic | ollama | openai | gemini
    QUANTUMFLEX_<ROLE>_MODEL      model identifier for that provider (required for cloud)
    QUANTUMFLEX_<ROLE>_LOCAL_MODEL  local fallback model for that role
    QUANTUMFLEX_CLOUD_EGRESS      must be "enabled" for any cloud call (default: zero-WAN)

ROLE ∈ ARCHITECT, DEVELOPER, QA, ORACLE_AUDITOR, VERIFICATION, FALLBACK

Fabric invariants (enforced, not advisory):
  I1. VERIFICATION must resolve to a local provider. Verification authority is never outsourced.
  I2. ORACLE_AUDITOR must not be the same provider+model as QA_GENERATOR (independent judgement).
  I3. Any cloud failure (unavailable, auth, rate-limit exhaustion, timeout, egress disabled)
      degrades to the role's local model. QuantumFlex stays operational with zero cloud access.

Deterministic gates (AST Guard, Reference Oracle, hidden-invariant tests) are not
LLM roles and never pass through this registry.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

from mcp_layer.providers.base import (
    GenerationResult,
    LLMProvider,
    ProviderConfigError,
    ProviderError,
    ProviderHealth,
    ProviderRole,
    TokenLedger,
)
from mcp_layer.security.data_classification_guard import (
    CloudEgressViolationError,
    DataClassification,
    DataClassificationGuard,
    EgressPolicyEnforcer,
    LifecycleClassificationTracker,
    LocalModelPolicy,
    LocalPolicyViolationError,
    PHIAuditLedger,
    sanitize_phi_structure,
    sanitize_phi_text,
)

logger = logging.getLogger("qflex.providers.registry")

_ENV_ROLE_KEY: Dict[ProviderRole, str] = {
    ProviderRole.ARCHITECT: "ARCHITECT",
    ProviderRole.DEVELOPER: "DEVELOPER",
    ProviderRole.QA_GENERATOR: "QA",
    ProviderRole.ORACLE_AUDITOR: "ORACLE_AUDITOR",
    ProviderRole.VERIFICATION: "VERIFICATION",
    ProviderRole.FALLBACK: "FALLBACK",
}

# Local defaults mirror the v3.4 pipeline's model choices, so with no
# configuration at all the fabric behaves like v3.4 (all-local).
_DEFAULT_LOCAL_MODEL: Dict[ProviderRole, str] = {
    ProviderRole.ARCHITECT: "athena:latest",
    ProviderRole.DEVELOPER: "qwen2.5-coder:7b",
    ProviderRole.QA_GENERATOR: "qwen2.5-coder:7b",
    ProviderRole.ORACLE_AUDITOR: "amara:latest",
    ProviderRole.VERIFICATION: "amara:latest",
    ProviderRole.FALLBACK: "qwen2.5-coder:7b",
}

LOCAL_PROVIDER_NAME = "ollama"


@dataclass(frozen=True)
class RoleConfig:
    role: ProviderRole
    provider: str
    model: Optional[str]
    local_model: str

    def identity(self) -> tuple[str, Optional[str]]:
        return (self.provider, self.model)


def load_role_configs(env: Optional[Mapping[str, str]] = None) -> Dict[ProviderRole, RoleConfig]:
    env = os.environ if env is None else env
    out: Dict[ProviderRole, RoleConfig] = {}
    for role, key in _ENV_ROLE_KEY.items():
        provider = (env.get(f"QUANTUMFLEX_{key}_PROVIDER") or LOCAL_PROVIDER_NAME).strip().lower()
        model = (env.get(f"QUANTUMFLEX_{key}_MODEL") or "").strip() or None
        local_model = (env.get(f"QUANTUMFLEX_{key}_LOCAL_MODEL") or "").strip() or _DEFAULT_LOCAL_MODEL[role]
        if provider == LOCAL_PROVIDER_NAME and model is None:
            model = local_model
        out[role] = RoleConfig(role=role, provider=provider, model=model, local_model=local_model)
    return out


ProviderFactory = Callable[[], LLMProvider]


def _default_factories() -> Dict[str, ProviderFactory]:
    from mcp_layer.providers.anthropic_provider import AnthropicProvider
    from mcp_layer.providers.ollama_provider import OllamaProvider
    from mcp_layer.providers.placeholder_providers import GeminiProvider, OpenAIProvider

    return {
        "ollama": OllamaProvider,
        "anthropic": AnthropicProvider,
        "openai": OpenAIProvider,
        "gemini": GeminiProvider,
    }


class ProviderRegistry:
    def __init__(
        self,
        *,
        role_configs: Optional[Dict[ProviderRole, RoleConfig]] = None,
        providers: Optional[Dict[str, LLMProvider]] = None,
        factories: Optional[Dict[str, ProviderFactory]] = None,
        telemetry_path: Optional[Path] = None,
        phi_audit_ledger: Optional[PHIAuditLedger] = None,
        classification_guard: Optional[DataClassificationGuard] = None,
        egress_enforcer: Optional[EgressPolicyEnforcer] = None,
        local_model_policy: Optional[LocalModelPolicy] = None,
        enforce_local_policy_always: bool = False,
    ) -> None:
        self.role_configs = role_configs if role_configs is not None else load_role_configs()
        self._providers: Dict[str, LLMProvider] = dict(providers or {})
        self._factories = factories if factories is not None else _default_factories()
        self.token_ledger = TokenLedger()
        self.telemetry_path = telemetry_path
        self._telemetry_lock = threading.Lock()
        self.records: List[Dict[str, object]] = []
        self.phi_audit_ledger = phi_audit_ledger or PHIAuditLedger()
        self.classification_guard = classification_guard or DataClassificationGuard(audit_ledger=self.phi_audit_ledger)
        self.egress_enforcer = egress_enforcer or EgressPolicyEnforcer(audit_ledger=self.phi_audit_ledger)
        self.local_model_policy = local_model_policy or LocalModelPolicy(audit_ledger=self.phi_audit_ledger)
        self.enforce_local_policy_always = enforce_local_policy_always

    # ── provider instances ──
    def get_provider(self, name: str) -> LLMProvider:
        if name not in self._providers:
            factory = self._factories.get(name)
            if factory is None:
                raise ProviderConfigError(f"unknown provider '{name}'", provider=name)
            self._providers[name] = factory()
        return self._providers[name]

    # ── invariants ──
    def validate(self) -> List[str]:
        """Returns a list of invariant violations (empty == valid)."""
        violations: List[str] = []
        for role, cfg in self.role_configs.items():
            if cfg.provider not in self._factories and cfg.provider not in self._providers:
                violations.append(f"{role.value}: unknown provider '{cfg.provider}'")
        ver = self.role_configs[ProviderRole.VERIFICATION]
        if not self._is_local_name(ver.provider):
            violations.append(
                f"I1: verification must be local; configured provider '{ver.provider}' is not local"
            )
        qa = self.role_configs[ProviderRole.QA_GENERATOR]
        aud = self.role_configs[ProviderRole.ORACLE_AUDITOR]
        if qa.identity() == aud.identity():
            violations.append(
                f"I2: oracle_auditor must be independent of qa generator (both {qa.provider}/{qa.model})"
            )
        return violations

    def assert_valid(self) -> None:
        violations = self.validate()
        if violations:
            raise ProviderConfigError("; ".join(violations), provider="registry")

    def _is_local_name(self, name: str) -> bool:
        if name in self._providers:
            return bool(getattr(self._providers[name], "is_local", False))
        return name == LOCAL_PROVIDER_NAME

    # ── generation ──
    @staticmethod
    async def _invoke_provider(
        provider: LLMProvider,
        prompt: str,
        system: str,
        temperature: float,
        *,
        model: Optional[str],
        max_tokens: int,
        timeout_sec: Optional[float],
        agent_id: Optional[str],
        seed: Optional[int] = None,
    ) -> GenerationResult:
        kwargs: Dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "timeout_sec": timeout_sec,
        }
        if agent_id is not None:
            try:
                params = inspect.signature(provider.generate).parameters
                if "agent_id" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
                    kwargs["agent_id"] = agent_id
            except (TypeError, ValueError):
                pass
        if seed is not None:
            # v3.6.5: an explicit per-call seed, only for providers that accept one.
            try:
                params = inspect.signature(provider.generate).parameters
                if "seed" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
                    kwargs["seed"] = seed
            except (TypeError, ValueError):
                pass
        return await provider.generate(prompt, system, temperature, **kwargs)

    def _resolve_request_classification(
        self,
        *,
        role: ProviderRole,
        prompt: str,
        system: str,
        task_id: Optional[str],
        classification_context: Optional[LifecycleClassificationTracker],
        declared_classification: Optional[Any],
    ) -> DataClassification:
        combined = f"{system}\n{prompt}" if system else prompt
        if classification_context is not None:
            return classification_context.record_stage(
                f"model_request:{role.value}",
                combined,
                declared_classification=declared_classification,
                actor=f"role:{role.value}",
            )
        return self.classification_guard.classify(
            combined,
            declared_classification=declared_classification,
            stage=f"model_request:{role.value}",
            task_id=task_id,
        ).classification

    def _enforce_local_policy(
        self,
        eff_cls: DataClassification,
        *,
        provider_name: str,
        is_local: bool,
        model_name: str,
        target_node: Optional[str],
        task_id: Optional[str],
        stage: str,
    ) -> None:
        if eff_cls in (DataClassification.PHI, DataClassification.CONFIDENTIAL) or self.enforce_local_policy_always:
            self.local_model_policy.validate(
                eff_cls,
                provider_name=provider_name,
                is_local=is_local,
                model_name=model_name,
                target_node=target_node,
                task_id=task_id,
                stage=stage,
                enforce=True,
            )

    async def generate_for_role(
        self,
        role: ProviderRole,
        prompt: str,
        system: str = "",
        temperature: float = 0.2,
        *,
        max_tokens: int = 4096,
        timeout_sec: Optional[float] = None,
        task_id: Optional[str] = None,
        allow_fallback: bool = True,
        agent_id: Optional[str] = None,
        classification_context: Optional[LifecycleClassificationTracker] = None,
        declared_classification: Optional[Any] = None,
        seed: Optional[int] = None,
    ) -> GenerationResult:
        cfg = self.role_configs[role]

        if role is ProviderRole.VERIFICATION and not self._is_local_name(cfg.provider):
            raise ProviderConfigError("I1: verification role refuses non-local provider", provider=cfg.provider)

        eff_cls = self._resolve_request_classification(
            role=role,
            prompt=prompt,
            system=system,
            task_id=task_id,
            classification_context=classification_context,
            declared_classification=declared_classification,
        )
        is_primary_local = self._is_local_name(cfg.provider)

        provider = self.get_provider(cfg.provider)
        primary_ep = str(
            getattr(provider, "endpoint", "") or getattr(provider, "base_url", "") or ""
        )

        # Enforce cloud egress restriction before touching non-local providers for regulated tiers
        if not is_primary_local and eff_cls != DataClassification.PUBLIC:
            self.egress_enforcer.evaluate(
                eff_cls,
                provider_name=cfg.provider,
                is_local=False,
                endpoint=primary_ep,
                task_id=task_id,
                stage=f"model_request:{role.value}",
                enforce=True,
            )

        if is_primary_local:
            self.egress_enforcer.evaluate(
                eff_cls,
                provider_name=cfg.provider,
                is_local=True,
                endpoint=primary_ep,
                task_id=task_id,
                stage=f"pre_dispatch_endpoint:{role.value}",
                enforce=True,
            )
            self._enforce_local_policy(
                eff_cls,
                provider_name=cfg.provider,
                is_local=True,
                model_name=cfg.model or cfg.local_model,
                target_node=None,
                task_id=task_id,
                stage=f"pre_dispatch:{role.value}",
            )

        primary_error: Optional[ProviderError] = None
        try:
            result = await self._invoke_provider(
                provider,
                prompt,
                system,
                temperature,
                model=cfg.model,
                max_tokens=max_tokens,
                timeout_sec=timeout_sec,
                agent_id=agent_id,
                seed=seed,
            )
            res_ep = str(result.details.get("endpoint", "") or primary_ep)
            if result.is_local:
                self.egress_enforcer.evaluate(
                    eff_cls,
                    provider_name=result.provider,
                    is_local=True,
                    endpoint=res_ep,
                    task_id=task_id,
                    stage=f"post_dispatch_endpoint:{role.value}",
                    enforce=True,
                )
                self._enforce_local_policy(
                    eff_cls,
                    provider_name=result.provider,
                    is_local=True,
                    model_name=result.model,
                    target_node=result.target_node,
                    task_id=task_id,
                    stage=f"post_dispatch:{role.value}",
                )
            elif eff_cls != DataClassification.PUBLIC:
                self.egress_enforcer.evaluate(
                    eff_cls,
                    provider_name=result.provider,
                    is_local=False,
                    endpoint=res_ep,
                    task_id=task_id,
                    stage=f"post_dispatch_egress:{role.value}",
                    enforce=True,
                )
            result.role = role.value
            result.details["data_classification"] = eff_cls.value
            self._record(result, task_id)
            return result
        except (ProviderConfigError, CloudEgressViolationError, LocalPolicyViolationError):
            raise
        except ProviderError as exc:
            if eff_cls == DataClassification.PHI and not is_primary_local:
                raise CloudEgressViolationError(
                    "PHI primary non-local error cannot fall back; aborting fail-closed"
                ) from exc
            primary_error = exc
            safe_exc_msg = sanitize_phi_text(str(exc))[0] if eff_cls == DataClassification.PHI else str(exc)
            logger.warning("[PROVIDER-FABRIC] %s via %s failed: %s", role.value, cfg.provider, safe_exc_msg)

        local = self.get_provider(LOCAL_PROVIDER_NAME)
        if not bool(getattr(local, "is_local", False)):
            raise CloudEgressViolationError(
                f"Local fallback provider '{LOCAL_PROVIDER_NAME}' must report is_local=True"
            )
        if not allow_fallback or (cfg.provider == LOCAL_PROVIDER_NAME and cfg.model == cfg.local_model):
            raise primary_error  # nothing different to fall back to

        fb_ep = str(getattr(local, "endpoint", "") or getattr(local, "base_url", "") or "")
        self.egress_enforcer.evaluate(
            eff_cls,
            provider_name=LOCAL_PROVIDER_NAME,
            is_local=True,
            endpoint=fb_ep,
            task_id=task_id,
            stage=f"fallback_pre_dispatch_endpoint:{role.value}",
            enforce=True,
        )
        self._enforce_local_policy(
            eff_cls,
            provider_name=LOCAL_PROVIDER_NAME,
            is_local=True,
            model_name=cfg.local_model,
            target_node=None,
            task_id=task_id,
            stage=f"fallback_pre_dispatch:{role.value}",
        )
        result = await self._invoke_provider(
            local,
            prompt,
            system,
            temperature,
            model=cfg.local_model,
            max_tokens=max_tokens,
            timeout_sec=timeout_sec,
            agent_id=agent_id,
            seed=seed,
        )
        fb_res_ep = str(result.details.get("endpoint", "") or fb_ep)
        self.egress_enforcer.evaluate(
            eff_cls,
            provider_name=result.provider,
            is_local=result.is_local,
            endpoint=fb_res_ep,
            task_id=task_id,
            stage=f"fallback_post_dispatch_endpoint:{role.value}",
            enforce=True,
        )
        self._enforce_local_policy(
            eff_cls,
            provider_name=result.provider,
            is_local=result.is_local,
            model_name=result.model,
            target_node=result.target_node,
            task_id=task_id,
            stage=f"fallback_post_dispatch:{role.value}",
        )
        result.role = role.value
        result.fallback_used = True
        raw_fb_reason = f"{type(primary_error).__name__}: {primary_error}"
        result.fallback_reason = (
            sanitize_phi_text(raw_fb_reason)[0] if eff_cls == DataClassification.PHI else raw_fb_reason
        )
        result.details["data_classification"] = eff_cls.value
        self._record(result, task_id)
        return result

    async def health(self) -> Dict[str, ProviderHealth]:
        names = {cfg.provider for cfg in self.role_configs.values()} | {LOCAL_PROVIDER_NAME}
        out: Dict[str, ProviderHealth] = {}
        for name in sorted(names):
            try:
                out[name] = await self.get_provider(name).health_check()
            except ProviderError as exc:
                out[name] = ProviderHealth(name, False, self._is_local_name(name), reason=str(exc))
        return out

    # ── telemetry ──
    def _record(self, result: GenerationResult, task_id: Optional[str]) -> None:
        self.token_ledger.record(result)
        rec: Dict[str, Any] = {"ts": time.time(), "task_id": task_id, **result.telemetry()}
        if result.details.get("data_classification") == DataClassification.PHI.value:
            rec = sanitize_phi_structure(rec)
        with self._telemetry_lock:
            self.records.append(rec)
            if self.telemetry_path:
                self.telemetry_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.telemetry_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")

    def provider_map(self) -> Dict[str, str]:
        """Role → configured provider, for the per-task verification contract record."""
        return {f"{r.value}_provider": c.provider for r, c in self.role_configs.items()}
