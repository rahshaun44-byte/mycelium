# mcp_layer/providers/base.py
"""
QuantumFlex v3.5 — Pluggable Model Provider Fabric: core contract.

Design principle:
    Intelligence may be outsourced. Execution, verification, security, and
    ownership remain under QuantumFlex control.

Every provider (local or cloud) implements `LLMProvider`. Providers only
*generate text*. They never decide correctness — that authority belongs to the
deterministic AST Guard, Reference Oracle, and hidden-invariant verification,
which do not run through this layer at all.
"""

from __future__ import annotations

import asyncio
import logging
import random
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Dict, Optional, Protocol, TypeVar, runtime_checkable

logger = logging.getLogger("qflex.providers")

T = TypeVar("T")


# ── Roles ─────────────────────────────────────────────────────────────────────
class ProviderRole(str, Enum):
    ARCHITECT = "architect"
    DEVELOPER = "developer"
    QA_GENERATOR = "qa"
    ORACLE_AUDITOR = "oracle_auditor"
    VERIFICATION = "verification"
    FALLBACK = "fallback"


# ── Results ───────────────────────────────────────────────────────────────────
@dataclass
class GenerationResult:
    text: str
    provider: str
    model: str
    is_local: bool
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    attempts: int = 1
    stop_reason: Optional[str] = None
    target_node: Optional[str] = None
    role: Optional[str] = None
    fallback_used: bool = False
    fallback_reason: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)

    def telemetry(self) -> Dict[str, Any]:
        """Flat record suitable for benchmark telemetry (no prompt/response bodies)."""
        return {
            "role": self.role,
            "provider": self.provider,
            "model": self.model,
            "model_id": self.model,
            "is_local": self.is_local,
            "target_node": self.target_node,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": self.cost_usd,
            "latency_ms": self.latency_ms,
            "attempts": self.attempts,
            "stop_reason": self.stop_reason,
            "fallback_used": self.fallback_used,
            "fallback_reason": self.fallback_reason,
            "data_classification": self.details.get("data_classification"),
        }


# ── Structured errors ─────────────────────────────────────────────────────────
class ProviderError(Exception):
    """Base class. `retryable` tells the retry policy whether to try again."""

    retryable: bool = False

    def __init__(self, message: str, *, provider: str = "unknown", retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.retry_after = retry_after


class ProviderUnavailableError(ProviderError):
    """Provider not configured, egress disabled, missing credentials, or adapter absent."""


class ProviderConfigError(ProviderError):
    """Configuration violates a fabric invariant (e.g. cloud verification)."""


class ProviderAuthError(ProviderError):
    """Credentials rejected. Never retried."""


class ProviderBadRequestError(ProviderError):
    """Request rejected as malformed / unsupported. Never retried."""


class ProviderRateLimitError(ProviderError):
    retryable = True


class ProviderTimeoutError(ProviderError):
    retryable = True


class ProviderConnectionError(ProviderError):
    retryable = True


class ProviderServerError(ProviderError):
    """5xx / overloaded."""

    retryable = True


class ProviderResponseError(ProviderError):
    """Provider answered but the payload was unusable (e.g. empty text)."""

    retryable = True


# ── Retry policy ──────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay_sec: float = 1.0
    max_delay_sec: float = 20.0
    jitter: float = 0.25  # +/- fraction

    def delay_for(self, attempt: int, retry_after: Optional[float] = None) -> float:
        if retry_after is not None and retry_after > 0:
            return min(retry_after, self.max_delay_sec)
        raw = min(self.base_delay_sec * (2 ** (attempt - 1)), self.max_delay_sec)
        return max(0.0, raw * (1.0 + random.uniform(-self.jitter, self.jitter)))


SleepFn = Callable[[float], Awaitable[None]]


async def run_with_retries(
    op: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    provider: str,
    sleep: SleepFn = asyncio.sleep,
) -> tuple[T, int]:
    """Runs `op`, retrying only `ProviderError`s flagged retryable. Returns (result, attempts)."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return await op(), attempt
        except ProviderError as exc:
            if not exc.retryable or attempt >= policy.max_attempts:
                raise
            delay = policy.delay_for(attempt, exc.retry_after)
            logger.warning(
                "[PROVIDER:%s] %s on attempt %d/%d; retrying in %.2fs",
                provider, type(exc).__name__, attempt, policy.max_attempts, delay,
            )
            await sleep(delay)


# ── Token accounting ──────────────────────────────────────────────────────────
class TokenLedger:
    """Thread-safe cumulative token/call accounting keyed by (provider, model)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: Dict[tuple[str, str], Dict[str, float]] = {}

    def record(self, result: GenerationResult) -> None:
        key = (result.provider, result.model)
        with self._lock:
            row = self._rows.setdefault(
                key, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "latency_ms": 0.0}
            )
            row["calls"] += 1
            row["input_tokens"] += result.input_tokens
            row["output_tokens"] += result.output_tokens
            row["latency_ms"] += result.latency_ms

    def snapshot(self) -> Dict[str, Dict[str, float]]:
        with self._lock:
            return {f"{p}/{m}": dict(v) for (p, m), v in self._rows.items()}


# ── Health ────────────────────────────────────────────────────────────────────
@dataclass
class ProviderHealth:
    provider: str
    healthy: bool
    is_local: bool
    reason: Optional[str] = None
    checked_at: float = field(default_factory=time.time)


# ── The contract ──────────────────────────────────────────────────────────────
@runtime_checkable
class LLMProvider(Protocol):
    """Every model provider — local or cloud — implements this interface."""

    name: str
    is_local: bool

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
        ...

    async def health_check(self) -> ProviderHealth:
        ...
