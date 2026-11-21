# mcp_layer/providers/ollama_provider.py
"""
Local provider: wraps the existing, unmodified `MeshRouter.dispatch_inference`.

This preserves everything v3.4 relies on — g6pro/qfx-yoga routing, the model
suitability matrix, circuit breakers, IP-collision membrane, mesh failover and
the WORKLOAD_DISPATCH audit ledger. The provider fabric adds nothing on the
wire; it only normalises the result into `GenerationResult`.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, Optional

import httpx

from mcp_layer.providers.base import (
    GenerationResult,
    ProviderConnectionError,
    ProviderError,
    ProviderHealth,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RetryPolicy,
    SleepFn,
    run_with_retries,
)

_log = logging.getLogger("qflex.providers.ollama")


def _is_heavy_model(model: str) -> bool:
    m = model.lower()
    return "7b" in m or "amara" in m or "14b" in m


class OllamaProvider:
    name = "ollama"
    is_local = True

    def __init__(
        self,
        *,
        default_model: str = "qwen2.5-coder:7b",
        router: Any = None,
        timeout_sec: float = 120.0,
        retry_policy: Optional[RetryPolicy] = None,
        sleep: Optional[SleepFn] = None,
        loopback_endpoint: str = "http://127.0.0.1:11434",
    ) -> None:
        self.default_model = default_model
        self._router = router
        self.timeout_sec = timeout_sec
        # The mesh router already performs node failover internally, so one
        # extra fabric-level attempt is enough.
        self.retry_policy = retry_policy or RetryPolicy(max_attempts=2, base_delay_sec=2.0)
        self._sleep = sleep
        self.loopback_endpoint = loopback_endpoint

    def _get_router(self) -> Any:
        if self._router is None:
            from mcp_layer.mesh_router import mesh_router  # lazy: avoids mesh init on import

            self._router = mesh_router
        return self._router

    @staticmethod
    def _priority_for(model: str) -> Any:
        from mcp_layer.dispatcher import WorkloadPriority

        # Preserve Athena routing on qfx-yoga and 7B/Amara pinning (never thrash g6pro 8 GB).
        if "athena" in model.lower():
            return WorkloadPriority.ATHENA_RAG
        return WorkloadPriority.AGENT_EXECUTION if _is_heavy_model(model) else WorkloadPriority.INTERACTIVE_IDE

    async def generate(
        self,
        prompt: str,
        system: str = "",
        temperature: float = 0.2,
        *,
        model: Optional[str] = None,
        max_tokens: int = 4096,
        timeout_sec: Optional[float] = None,
        agent_id: str = "provider_fabric",
        seed: Optional[int] = None,
    ) -> GenerationResult:
        resolved_model = model or self.default_model
        router = self._get_router()
        options = self.sampling_options(temperature, seed=seed)
        priority = self._priority_for(resolved_model)
        t0 = time.monotonic()

        async def _call() -> Any:
            try:
                res = await router.dispatch_inference(
                    agent_id=agent_id,
                    prompt=prompt,
                    priority=priority,
                    requested_model=resolved_model,
                    system_prompt=system or None,
                    timeout_sec=timeout_sec or self.timeout_sec,
                    options=options,
                )
            except ProviderError:
                raise
            except (TimeoutError, httpx.TimeoutException) as exc:
                raise ProviderTimeoutError(f"{type(exc).__name__}: {exc}", provider=self.name) from exc
            except Exception as exc:  # noqa: BLE001
                text = str(exc).lower()
                cls = ProviderTimeoutError if "timed out" in text or "timeout" in text else ProviderConnectionError
                raise cls(f"{type(exc).__name__}: {exc}", provider=self.name) from exc
            if not (res.response_text or "").strip():
                raise ProviderResponseError("empty response from local model", provider=self.name)
            return res

        retry_kwargs = {"sleep": self._sleep} if self._sleep else {}
        res, attempts = await run_with_retries(_call, self.retry_policy, provider=self.name, **retry_kwargs)
        # v3.6.5: one auditable line per call, so every role's sampling can be checked afterwards.
        _log.info(
            "[PROVIDER:ollama] call agent=%s model=%s node=%s options=%s latency_ms=%.0f tokens_out=%s",
            agent_id, res.model, res.target_node, json.dumps(options, sort_keys=True),
            (time.monotonic() - t0) * 1000.0, int(res.tokens_evaluated or 0),
        )

        return GenerationResult(
            text=res.response_text,
            provider=self.name,
            model=res.model,
            is_local=True,
            input_tokens=0,  # MeshRouter surfaces eval_count (output) only
            output_tokens=int(res.tokens_evaluated or 0),
            latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
            attempts=attempts,
            target_node=res.target_node,
            details={
                "router_status": res.status,
                **(res.details or {}),
                "temperature_applied": True,
                "sampling_options": options,
            },
        )

    @staticmethod
    def sampling_options(temperature: float, seed: Optional[int] = None) -> Dict[str, Any]:
        """Ollama `options` for one call: the requested temperature, plus a seed.

        An explicit `seed` (v3.6.5: the Developer's per-(run, attempt) seed) wins; otherwise
        the fixed QF_OLLAMA_SEED is used when set (reproducible judges). Before v3.6.4 neither
        reached Ollama, so every role sampled at Ollama's default temperature."""
        options: Dict[str, Any] = {"temperature": float(temperature)}
        if seed is not None:
            options["seed"] = int(seed)
            return options
        seed = os.environ.get("QF_OLLAMA_SEED", "").strip()
        if seed:
            try:
                options["seed"] = int(seed)
            except ValueError as exc:
                raise ValueError(f"QF_OLLAMA_SEED must be an integer, got {seed!r}") from exc
        return options

    async def health_check(self) -> ProviderHealth:
        """Healthy if any mesh node reports ollama healthy, else probe loopback directly."""
        try:
            registry = getattr(self._get_router(), "registry", None)
            snap = registry.get_cached_snapshot_sync() if registry else None
            if snap and getattr(snap, "nodes", None):
                healthy = [n for n in snap.nodes if registry.is_service_healthy(n, "ollama")]
                if healthy:
                    return ProviderHealth(self.name, True, True, reason=f"healthy nodes: {healthy}")
        except Exception:  # noqa: BLE001 — fall through to direct probe
            pass
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(f"{self.loopback_endpoint}/api/tags")
            if r.status_code == 200:
                return ProviderHealth(self.name, True, True, reason="loopback ollama reachable")
            return ProviderHealth(self.name, False, True, reason=f"loopback HTTP {r.status_code}")
        except Exception as exc:  # noqa: BLE001
            return ProviderHealth(self.name, False, True, reason=str(ProviderUnavailableError(str(exc))))
