# mcp_layer/providers/anthropic_provider.py
"""
Claude adapter using the official Anthropic Python SDK (`AsyncAnthropic`).

Compliance posture:
  * Authenticates only with the operator's own `ANTHROPIC_API_KEY` (official API).
    Never reads, extracts, or reuses Claude Pro/Max subscription session tokens.
  * Model identifiers come from configuration, never hardcoded, so model
    upgrades do not require code changes.

Sovereignty posture:
  * QuantumFlex defaults to zero-WAN. This adapter refuses to make any network
    call unless `QUANTUMFLEX_CLOUD_EGRESS=enabled` is set explicitly. It does
    NOT go through (or weaken) the mesh CFAA/IP membrane, which governs LAN
    nodes only.
"""

from __future__ import annotations

import inspect
import os
import time
from typing import Any, Optional

from mcp_layer.providers.base import (
    GenerationResult,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderConnectionError,
    ProviderError,
    ProviderHealth,
    ProviderRateLimitError,
    ProviderResponseError,
    ProviderServerError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RetryPolicy,
    SleepFn,
    run_with_retries,
)

CLOUD_EGRESS_ENV = "QUANTUMFLEX_CLOUD_EGRESS"
QF_ALLOW_CLOUD_EGRESS_ENV = "QF_ALLOW_CLOUD_EGRESS"

# Approximate USD per 1M tokens (input, output) for audit cost accounting
_MODEL_PRICING_PER_MTok: dict[str, tuple[float, float]] = {
    "opus": (15.0, 75.0),
    "sonnet": (3.0, 15.0),
    "haiku": (0.80, 4.0),
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    m = (model or "").lower()
    in_rate, out_rate = (3.0, 15.0)  # default to Sonnet tier if unknown
    for family, rates in _MODEL_PRICING_PER_MTok.items():
        if family in m:
            in_rate, out_rate = rates
            break
    cost = (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0
    return round(cost, 6)


def cloud_egress_enabled() -> bool:
    for var in (QF_ALLOW_CLOUD_EGRESS_ENV, CLOUD_EGRESS_ENV):
        val = os.environ.get(var, "").strip().lower()
        if val in ("1", "true", "enabled", "yes"):
            return True
    return False


def _map_sdk_exception(exc: Exception, provider: str) -> ProviderError:
    """Translate Anthropic SDK exceptions into the fabric's structured taxonomy."""
    import anthropic  # local import: SDK is optional for local-only deployments

    msg = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, anthropic.APITimeoutError):  # subclass of APIConnectionError — check first
        return ProviderTimeoutError(msg, provider=provider)
    if isinstance(exc, anthropic.APIConnectionError):
        return ProviderConnectionError(msg, provider=provider)
    if isinstance(exc, anthropic.RateLimitError):
        retry_after = None
        try:
            ra = exc.response.headers.get("retry-after")
            retry_after = float(ra) if ra is not None else None
        except Exception:
            retry_after = None
        return ProviderRateLimitError(msg, provider=provider, retry_after=retry_after)
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return ProviderAuthError(msg, provider=provider)
    if isinstance(exc, (anthropic.BadRequestError, anthropic.NotFoundError, anthropic.UnprocessableEntityError)):
        return ProviderBadRequestError(msg, provider=provider)
    if isinstance(exc, anthropic.APIStatusError):
        status = getattr(exc, "status_code", 0) or 0
        if status >= 500 or status == 529:
            return ProviderServerError(msg, provider=provider)
        return ProviderBadRequestError(msg, provider=provider)
    return ProviderError(msg, provider=provider)


class AnthropicProvider:
    name = "anthropic"
    is_local = False

    def __init__(
        self,
        *,
        default_model: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout_sec: float = 120.0,
        retry_policy: Optional[RetryPolicy] = None,
        client: Any = None,
        sleep: Optional[SleepFn] = None,
    ) -> None:
        self.default_model = default_model
        self._api_key = api_key  # resolved lazily from env if None
        self.timeout_sec = timeout_sec
        self.retry_policy = retry_policy or RetryPolicy()
        self._client = client  # injectable for tests
        self._sleep = sleep
        self._supports_temperature: Optional[bool] = None

    # ── internals ──
    def _resolve_key(self) -> Optional[str]:
        return self._api_key or os.environ.get("ANTHROPIC_API_KEY") or None

    def _assert_usable(self) -> None:
        if not cloud_egress_enabled():
            raise ProviderUnavailableError(
                f"cloud egress disabled ({CLOUD_EGRESS_ENV} not enabled); QuantumFlex is in zero-WAN mode",
                provider=self.name,
            )
        if self._client is None and not self._resolve_key():
            raise ProviderUnavailableError("ANTHROPIC_API_KEY not configured", provider=self.name)

    def _get_client(self) -> Any:
        if self._client is None:
            from anthropic import AsyncAnthropic

            # SDK retries disabled: the fabric applies one uniform RetryPolicy across providers.
            self._client = AsyncAnthropic(api_key=self._resolve_key(), max_retries=0, timeout=self.timeout_sec)
        return self._client

    def _temperature_supported(self, client: Any) -> bool:
        if self._supports_temperature is None:
            try:
                params = inspect.signature(client.messages.create).parameters
                self._supports_temperature = "temperature" in params or any(
                    p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
                )
            except (TypeError, ValueError):
                self._supports_temperature = False
        return self._supports_temperature

    # ── contract ──
    async def generate(
        self,
        prompt: str,
        system: str = "",
        temperature: float = 0.2,
        *,
        model: Optional[str] = None,
        max_tokens: int = 4096,
        timeout_sec: Optional[float] = None,
    ) -> GenerationResult:
        self._assert_usable()
        resolved_model = model or self.default_model
        if not resolved_model:
            raise ProviderUnavailableError(
                "no Anthropic model configured (set QUANTUMFLEX_<ROLE>_MODEL)", provider=self.name
            )

        client = self._get_client()
        kwargs: dict[str, Any] = {
            "model": resolved_model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
            "timeout": timeout_sec or self.timeout_sec,
        }
        if system:
            kwargs["system"] = system
        temperature_applied = self._temperature_supported(client)
        if temperature_applied:
            kwargs["temperature"] = temperature

        t0 = time.monotonic()

        async def _call() -> Any:
            try:
                resp = await client.messages.create(**kwargs)
            except ProviderError:
                raise
            except Exception as exc:  # noqa: BLE001 — mapped to structured taxonomy
                raise _map_sdk_exception(exc, self.name) from exc
            text = "".join(
                getattr(b, "text", "") for b in (getattr(resp, "content", None) or []) if getattr(b, "type", None) == "text"
            )
            if not text.strip():
                raise ProviderResponseError(
                    f"empty text response (stop_reason={getattr(resp, 'stop_reason', None)})", provider=self.name
                )
            return resp, text

        retry_kwargs = {"sleep": self._sleep} if self._sleep else {}
        (resp, text), attempts = await run_with_retries(_call, self.retry_policy, provider=self.name, **retry_kwargs)

        usage = getattr(resp, "usage", None)
        in_tok = int(getattr(usage, "input_tokens", 0) or 0)
        out_tok = int(getattr(usage, "output_tokens", 0) or 0)
        actual_model = getattr(resp, "model", None) or resolved_model
        return GenerationResult(
            text=text,
            provider=self.name,
            model=actual_model,
            is_local=False,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=estimate_cost_usd(actual_model, in_tok, out_tok),
            latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
            attempts=attempts,
            stop_reason=getattr(resp, "stop_reason", None),
            target_node="api.anthropic.com",
            details={"temperature_applied": temperature_applied, "requested_model": resolved_model},
        )

    async def health_check(self, live: bool = False) -> ProviderHealth:
        """Config-level check by default (no network, no spend). `live=True` lists models."""
        try:
            self._assert_usable()
        except ProviderUnavailableError as exc:
            return ProviderHealth(self.name, healthy=False, is_local=False, reason=str(exc))
        if not live:
            return ProviderHealth(self.name, healthy=True, is_local=False, reason="configured (not probed)")
        try:
            await self._get_client().models.list(limit=1)
            return ProviderHealth(self.name, healthy=True, is_local=False, reason="live probe ok")
        except Exception as exc:  # noqa: BLE001
            return ProviderHealth(self.name, healthy=False, is_local=False, reason=str(_map_sdk_exception(exc, self.name)))
