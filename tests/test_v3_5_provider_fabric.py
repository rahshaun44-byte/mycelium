# tests/test_v3_5_provider_fabric.py
"""
QuantumFlex v3.5 — Provider Fabric verification (mocked; no cloud calls, no spend).

Covers: Anthropic adapter mapping, egress/credential gating, retry/rate-limit
handling, error taxonomy, role routing from config, local fallback, fabric
invariants (local-only verification, independent oracle auditor), the Ollama
adapter's delegation to the unchanged MeshRouter, and the Provider Independence
Test (WAN blocked at the socket layer).

Live local check (real Ollama, WAN blocked) runs only with QF_LIVE_PROVIDER_TEST=1.
"""

from __future__ import annotations

import asyncio
import os
import socket
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, List, Optional

import anthropic
import httpx
import pytest

from mcp_layer.providers import (
    GenerationResult,
    LLMProvider,
    ProviderAuthError,
    ProviderConfigError,
    ProviderConnectionError,
    ProviderHealth,
    ProviderRateLimitError,
    ProviderRegistry,
    ProviderRole,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RetryPolicy,
    load_role_configs,
)
from mcp_layer.providers.anthropic_provider import AnthropicProvider
from mcp_layer.providers.ollama_provider import OllamaProvider
from mcp_layer.providers.placeholder_providers import GeminiProvider, OpenAIProvider

FAST_RETRY = RetryPolicy(max_attempts=3, base_delay_sec=0.0, max_delay_sec=0.0, jitter=0.0)
_REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def run(coro):
    return asyncio.run(coro)


async def _no_sleep(_s: float) -> None:
    return None


# ── fakes ─────────────────────────────────────────────────────────────────────
def _message(text: str = "def f():\n    return 1\n", model: str = "claude-test-model") -> Any:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        model=model,
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=120, output_tokens=45),
    )


class _ScriptedMessages:
    """`messages.create` that replays a script of exceptions / responses. No temperature param."""

    def __init__(self, script: List[Any]) -> None:
        self.script = list(script)
        self.calls: List[dict] = []

    async def create(self, *, model, max_tokens, messages, system=None, timeout=None):  # noqa: ANN001
        self.calls.append(dict(model=model, max_tokens=max_tokens, messages=messages, system=system, timeout=timeout))
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class _TempMessages(_ScriptedMessages):
    async def create(self, *, model, max_tokens, messages, system=None, timeout=None, temperature=None):  # noqa: ANN001
        self.calls.append(dict(model=model, temperature=temperature))
        return self.script.pop(0)


def _client(messages: _ScriptedMessages) -> Any:
    return SimpleNamespace(messages=messages)


@dataclass
class FakeLocalProvider:
    name: str = "ollama"
    is_local: bool = True
    calls: List[dict] = field(default_factory=list)

    async def generate(self, prompt, system="", temperature=0.2, *, model=None, max_tokens=4096, timeout_sec=None):  # noqa: ANN001
        self.calls.append({"model": model, "prompt": prompt})
        return GenerationResult(text=f"local:{model}", provider=self.name, model=model or "?", is_local=True, target_node="qfx-yoga")

    async def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, True)


@pytest.fixture
def egress(monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-a-real-key")


def _cloud_env(**overrides: str) -> dict:
    env = {
        "QUANTUMFLEX_ARCHITECT_PROVIDER": "anthropic",
        "QUANTUMFLEX_ARCHITECT_MODEL": "cfg-architect-model",
        "QUANTUMFLEX_DEVELOPER_PROVIDER": "anthropic",
        "QUANTUMFLEX_DEVELOPER_MODEL": "cfg-developer-model",
        "QUANTUMFLEX_QA_PROVIDER": "anthropic",
        "QUANTUMFLEX_QA_MODEL": "cfg-qa-model",
        "QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER": "ollama",
        "QUANTUMFLEX_VERIFICATION_PROVIDER": "ollama",
    }
    env.update(overrides)
    return env


# ── 1. Protocol conformance ───────────────────────────────────────────────────
def test_all_adapters_satisfy_llmprovider_protocol():
    for p in (AnthropicProvider(), OllamaProvider(router=object()), OpenAIProvider(), GeminiProvider(), FakeLocalProvider()):
        assert isinstance(p, LLMProvider), type(p).__name__


# ── 2. Anthropic adapter ──────────────────────────────────────────────────────
def test_anthropic_generate_maps_response_tokens_and_model(egress):
    msgs = _ScriptedMessages([_message(model="claude-resolved-id")])
    p = AnthropicProvider(default_model="cfg-model", client=_client(msgs), retry_policy=FAST_RETRY, sleep=_no_sleep)
    r = run(p.generate("write f", system="be terse"))
    assert r.text.startswith("def f")
    assert (r.provider, r.model, r.is_local) == ("anthropic", "claude-resolved-id", False)
    assert (r.input_tokens, r.output_tokens, r.attempts) == (120, 45, 1)
    assert msgs.calls[0]["model"] == "cfg-model" and msgs.calls[0]["system"] == "be terse"
    assert r.details["temperature_applied"] is False  # SDK signature without temperature → omitted, not forced


def test_anthropic_passes_temperature_only_when_sdk_supports_it(egress):
    msgs = _TempMessages([_message()])
    p = AnthropicProvider(default_model="m", client=_client(msgs), retry_policy=FAST_RETRY)
    r = run(p.generate("x", temperature=0.1))
    assert msgs.calls[0]["temperature"] == 0.1 and r.details["temperature_applied"] is True


def test_anthropic_model_must_come_from_config(egress):
    p = AnthropicProvider(client=_client(_ScriptedMessages([])))
    with pytest.raises(ProviderUnavailableError, match="no Anthropic model configured"):
        run(p.generate("x"))


def test_anthropic_refuses_network_when_egress_disabled(monkeypatch):
    monkeypatch.delenv("QUANTUMFLEX_CLOUD_EGRESS", raising=False)
    msgs = _ScriptedMessages([_message()])
    p = AnthropicProvider(default_model="m", client=_client(msgs))
    with pytest.raises(ProviderUnavailableError, match="zero-WAN"):
        run(p.generate("x"))
    assert msgs.calls == []  # never touched the client


def test_anthropic_requires_api_key(monkeypatch):
    monkeypatch.setenv("QUANTUMFLEX_CLOUD_EGRESS", "enabled")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ProviderUnavailableError, match="ANTHROPIC_API_KEY"):
        run(AnthropicProvider(default_model="m").generate("x"))
    h = run(AnthropicProvider(default_model="m").health_check())
    assert h.healthy is False and "ANTHROPIC_API_KEY" in h.reason


def test_rate_limit_is_retried_and_honours_retry_after(egress):
    rl = anthropic.RateLimitError("slow down", response=httpx.Response(429, headers={"retry-after": "3"}, request=_REQ), body=None)
    msgs = _ScriptedMessages([rl, _message()])
    slept: List[float] = []

    async def rec_sleep(s: float) -> None:
        slept.append(s)

    p = AnthropicProvider(default_model="m", client=_client(msgs), retry_policy=RetryPolicy(max_attempts=3, max_delay_sec=10), sleep=rec_sleep)
    r = run(p.generate("x"))
    assert r.attempts == 2 and slept == [3.0]


def test_auth_error_is_not_retried(egress):
    err = anthropic.AuthenticationError("bad key", response=httpx.Response(401, request=_REQ), body=None)
    msgs = _ScriptedMessages([err, _message()])
    p = AnthropicProvider(default_model="m", client=_client(msgs), retry_policy=FAST_RETRY, sleep=_no_sleep)
    with pytest.raises(ProviderAuthError):
        run(p.generate("x"))
    assert len(msgs.calls) == 1


def test_timeouts_exhaust_retry_budget(egress):
    msgs = _ScriptedMessages([anthropic.APITimeoutError(request=_REQ) for _ in range(3)])
    p = AnthropicProvider(default_model="m", client=_client(msgs), retry_policy=FAST_RETRY, sleep=_no_sleep)
    with pytest.raises(ProviderTimeoutError):
        run(p.generate("x"))
    assert len(msgs.calls) == 3


def test_overloaded_5xx_is_retryable(egress):
    err = anthropic.InternalServerError("boom", response=httpx.Response(500, request=_REQ), body=None)
    msgs = _ScriptedMessages([err, _message()])
    p = AnthropicProvider(default_model="m", client=_client(msgs), retry_policy=FAST_RETRY, sleep=_no_sleep)
    assert run(p.generate("x")).attempts == 2


# ── 3. Registry: config, routing, invariants ─────────────────────────────────
def test_default_config_is_all_local_and_valid():
    cfgs = load_role_configs(env={})
    assert {c.provider for c in cfgs.values()} == {"ollama"}
    assert ProviderRegistry(role_configs=cfgs).validate() == []


def test_role_models_resolved_from_config_not_code(egress):
    cfgs = load_role_configs(env=_cloud_env())
    assert cfgs[ProviderRole.DEVELOPER].model == "cfg-developer-model"
    msgs = _ScriptedMessages([_message()])
    reg = ProviderRegistry(
        role_configs=cfgs,
        providers={
            "anthropic": AnthropicProvider(client=_client(msgs), retry_policy=FAST_RETRY, sleep=_no_sleep),
            "ollama": FakeLocalProvider(),
        },
    )
    r = run(reg.generate_for_role(ProviderRole.DEVELOPER, "implement", task_id="v35-t"))
    assert msgs.calls[0]["model"] == "cfg-developer-model"
    assert r.role == "developer" and not r.fallback_used
    assert reg.records[-1]["task_id"] == "v35-t" and reg.records[-1]["provider"] == "anthropic"
    assert reg.token_ledger.snapshot()["anthropic/claude-test-model"]["input_tokens"] == 120


def test_invariant_I1_verification_cannot_be_cloud():
    reg = ProviderRegistry(role_configs=load_role_configs(env=_cloud_env(QUANTUMFLEX_VERIFICATION_PROVIDER="anthropic")))
    assert any(v.startswith("I1") for v in reg.validate())
    with pytest.raises(ProviderConfigError):
        reg.assert_valid()
    with pytest.raises(ProviderConfigError):
        run(reg.generate_for_role(ProviderRole.VERIFICATION, "verify"))


def test_invariant_I2_oracle_auditor_must_be_independent_of_qa():
    env = _cloud_env(QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER="anthropic", QUANTUMFLEX_ORACLE_AUDITOR_MODEL="cfg-qa-model")
    assert any(v.startswith("I2") for v in ProviderRegistry(role_configs=load_role_configs(env=env)).validate())
    env_ok = _cloud_env(QUANTUMFLEX_ORACLE_AUDITOR_PROVIDER="anthropic", QUANTUMFLEX_ORACLE_AUDITOR_MODEL="other-model")
    assert ProviderRegistry(role_configs=load_role_configs(env=env_ok)).validate() == []


def test_unknown_provider_is_a_config_violation():
    reg = ProviderRegistry(role_configs=load_role_configs(env={"QUANTUMFLEX_DEVELOPER_PROVIDER": "mystery"}))
    assert any("unknown provider 'mystery'" in v for v in reg.validate())


@pytest.mark.parametrize("provider_name", ["openai", "gemini"])
def test_unimplemented_providers_degrade_to_local_with_reason(provider_name):
    env = {"QUANTUMFLEX_DEVELOPER_PROVIDER": provider_name, "QUANTUMFLEX_DEVELOPER_MODEL": "x"}
    local = FakeLocalProvider()
    reg = ProviderRegistry(role_configs=load_role_configs(env=env), providers={"ollama": local})
    r = run(reg.generate_for_role(ProviderRole.DEVELOPER, "p"))
    assert r.fallback_used and "not implemented" in r.fallback_reason and r.provider == "ollama"


def test_cloud_failure_falls_back_to_role_local_model(egress):
    msgs = _ScriptedMessages([anthropic.APIConnectionError(request=_REQ) for _ in range(3)])
    local = FakeLocalProvider()
    reg = ProviderRegistry(
        role_configs=load_role_configs(env=_cloud_env()),
        providers={"anthropic": AnthropicProvider(client=_client(msgs), retry_policy=FAST_RETRY, sleep=_no_sleep), "ollama": local},
    )
    r = run(reg.generate_for_role(ProviderRole.QA_GENERATOR, "tests please"))
    assert r.fallback_used and r.is_local and r.model == "qwen2.5-coder:7b"
    assert "ProviderConnectionError" in r.fallback_reason
    assert reg.records[-1]["fallback_used"] is True


def test_fallback_can_be_disabled_for_controlled_experiments(egress):
    msgs = _ScriptedMessages([anthropic.APIConnectionError(request=_REQ) for _ in range(3)])
    reg = ProviderRegistry(
        role_configs=load_role_configs(env=_cloud_env()),
        providers={"anthropic": AnthropicProvider(client=_client(msgs), retry_policy=FAST_RETRY, sleep=_no_sleep), "ollama": FakeLocalProvider()},
    )
    with pytest.raises(ProviderConnectionError):
        run(reg.generate_for_role(ProviderRole.DEVELOPER, "p", allow_fallback=False))


# ── 4. Ollama adapter delegates to the unchanged MeshRouter ──────────────────
class _FakeRouter:
    def __init__(self, fail_times: int = 0) -> None:
        self.calls: List[dict] = []
        self.fail_times = fail_times
        self.registry = None

    async def dispatch_inference(self, **kw):
        self.calls.append(kw)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("MCP tool 'mesh.ollama.generate' timed out after 120.0s")
        return SimpleNamespace(response_text="ok", model=kw["requested_model"], target_node="qfx-yoga", tokens_evaluated=7, status="OK", details={})


def test_ollama_provider_pins_heavy_models_to_agent_execution():
    from mcp_layer.dispatcher import WorkloadPriority

    router = _FakeRouter()
    p = OllamaProvider(router=router)
    run(p.generate("a", model="qwen2.5-coder:7b"))
    run(p.generate("b", model="qwen2.5-coder:1.5b"))
    assert router.calls[0]["priority"] == WorkloadPriority.AGENT_EXECUTION
    assert router.calls[1]["priority"] == WorkloadPriority.INTERACTIVE_IDE


def test_ollama_provider_maps_router_timeout_and_retries():
    router = _FakeRouter(fail_times=1)
    r = run(OllamaProvider(router=router, retry_policy=FAST_RETRY, sleep=_no_sleep).generate("a"))
    assert r.attempts == 2 and r.is_local and r.output_tokens == 7
    with pytest.raises(ProviderTimeoutError):
        run(OllamaProvider(router=_FakeRouter(fail_times=5), retry_policy=FAST_RETRY, sleep=_no_sleep).generate("a"))


# ── 5. Provider Independence Test (WAN blocked at socket layer) ──────────────
@pytest.fixture
def wan_blocked(monkeypatch):
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    blocked: List[Any] = []

    def _is_loopback(addr: Any) -> bool:
        host = str(addr[0]) if isinstance(addr, tuple) else str(addr)
        return host in ("127.0.0.1", "::1", "localhost") or host.startswith("/")

    def guarded_connect(self, address):  # noqa: ANN001
        if self.family == socket.AF_UNIX or _is_loopback(address):
            return real_connect(self, address)
        blocked.append(address)
        raise PermissionError(f"QFSOV: WAN egress blocked to {address}")

    def guarded_connect_ex(self, address):  # noqa: ANN001
        if self.family == socket.AF_UNIX or _is_loopback(address):
            return real_connect_ex(self, address)
        blocked.append(address)
        return 13  # EACCES

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    return blocked


def test_provider_independence_real_sdk_with_wan_blocked(egress, wan_blocked, monkeypatch):
    """Cloud configured for every LLM role, real Anthropic SDK client, WAN cut:
    every role still completes on local providers and verification never left the host."""
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://203.0.113.10")  # TEST-NET-3: no DNS, deterministic block
    local = FakeLocalProvider()
    reg = ProviderRegistry(
        role_configs=load_role_configs(env=_cloud_env()),
        providers={"anthropic": AnthropicProvider(retry_policy=FAST_RETRY, sleep=_no_sleep, timeout_sec=5.0), "ollama": local},
    )
    reg.assert_valid()
    results = {role: run(reg.generate_for_role(role, f"task for {role.value}")) for role in ProviderRole}
    for role, r in results.items():
        assert r.is_local, role
    cloud_roles = {ProviderRole.ARCHITECT, ProviderRole.DEVELOPER, ProviderRole.QA_GENERATOR}
    assert all(results[r].fallback_used for r in cloud_roles)
    assert not results[ProviderRole.VERIFICATION].fallback_used
    assert wan_blocked, "expected the real SDK to attempt (and be denied) WAN egress"


@pytest.mark.skipif(os.environ.get("QF_LIVE_PROVIDER_TEST") != "1", reason="live local inference; set QF_LIVE_PROVIDER_TEST=1")
def test_provider_independence_live_local_ollama(egress, wan_blocked, monkeypatch):
    """Real Ollama on loopback, cloud configured but unreachable."""
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://203.0.113.10")
    reg = ProviderRegistry(
        role_configs=load_role_configs(env=_cloud_env()),
        providers={"anthropic": AnthropicProvider(retry_policy=FAST_RETRY, sleep=_no_sleep, timeout_sec=5.0)},
    )
    r = run(reg.generate_for_role(ProviderRole.DEVELOPER, "Reply with exactly: def add(a, b): return a + b", timeout_sec=120.0))
    assert r.fallback_used and r.is_local and r.provider == "ollama" and r.text.strip()
    assert r.target_node == "qfx-yoga"
