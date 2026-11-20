"""v3.6.4: requested sampling options actually reach Ollama.

Before v3.6.4 OllamaProvider accepted `temperature` but MeshRouter never sent an
`options` block, so every role (Developer/QA at 0.2, Auditor/Verifier at 0.0) sampled
at Ollama's default temperature (~0.8). These tests pin the whole path:
provider -> MeshRouter.dispatch_inference -> dispatcher arguments (primary and
fallback) -> the /api/generate JSON payload.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from mcp_layer.dispatcher import WorkloadPriority
from mcp_layer.mesh_router import MeshRouter, RoutingDecision
from mcp_layer.providers.ollama_provider import OllamaProvider


def run(coro):
    return asyncio.run(coro)


# ── provider -> router ─────────────────────────────────────────────────────────
class _RecordingRouter:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.registry = None

    async def dispatch_inference(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(response_text="ok", model=kw["requested_model"], target_node="qfx-yoga",
                               tokens_evaluated=3, status="OK", details={})


@pytest.fixture(autouse=True)
def _no_seed(monkeypatch):
    monkeypatch.delenv("QF_OLLAMA_SEED", raising=False)


@pytest.mark.parametrize("temperature", [0.0, 0.2, 0.7])
def test_requested_temperature_is_sent(temperature):
    router = _RecordingRouter()
    r = run(OllamaProvider(router=router).generate("p", temperature=temperature))
    assert router.calls[0]["options"] == {"temperature": temperature}
    assert r.details["temperature_applied"] is True
    assert r.details["sampling_options"] == {"temperature": temperature}


def test_default_temperature_is_sent_not_ollamas_default():
    router = _RecordingRouter()
    run(OllamaProvider(router=router).generate("p"))
    assert router.calls[0]["options"] == {"temperature": 0.2}


def test_seed_is_sent_when_configured(monkeypatch):
    monkeypatch.setenv("QF_OLLAMA_SEED", "1337")
    router = _RecordingRouter()
    run(OllamaProvider(router=router).generate("p", temperature=0.0))
    assert router.calls[0]["options"] == {"temperature": 0.0, "seed": 1337}


def test_invalid_seed_fails_loudly(monkeypatch):
    monkeypatch.setenv("QF_OLLAMA_SEED", "not-a-number")
    with pytest.raises(ValueError, match="QF_OLLAMA_SEED"):
        OllamaProvider.sampling_options(0.2)


# ── router -> dispatcher -> payload ──────────────────────────────────────────────
def _bare_router(dispatch_async) -> MeshRouter:
    """A MeshRouter with only what dispatch_inference touches; no mesh is started."""
    r = MeshRouter.__new__(MeshRouter)
    r.timeout_sec = 30.0
    r.dispatcher = SimpleNamespace(dispatch_async=dispatch_async)
    r.audit_ledger = SimpleNamespace(record_decision=lambda **_kw: None)
    r.registry = SimpleNamespace(mark_service_degraded=lambda *_a, **_kw: None)
    r.select_route = lambda priority, model: RoutingDecision(
        target_node="g6pro", target_endpoint="http://100.110.134.92:11434",
        model="qwen2.5-coder:1.5b", priority=priority)
    r._is_candidate_viable = lambda node, svc="ollama": (True, "http://127.0.0.1:11434", None)
    return r


def test_options_reach_the_dispatcher_on_the_primary_route():
    seen: List[Dict[str, Any]] = []

    async def dispatch_async(**kw):
        seen.append(kw["arguments"])
        return {"data": {"response": "ok", "eval_count": 1}}

    res = run(_bare_router(dispatch_async).dispatch_inference(
        agent_id="t", prompt="p", priority=WorkloadPriority.INTERACTIVE_IDE,
        options={"temperature": 0.0, "seed": 7}))
    assert res.status == "OK"
    assert seen[0]["options"] == {"temperature": 0.0, "seed": 7}


def test_options_survive_the_fallback_route(monkeypatch):
    import mcp_layer.mesh_router as mr
    monkeypatch.setattr(mr, "assert_authorized_node", lambda _e: None)
    seen: List[Dict[str, Any]] = []

    async def dispatch_async(**kw):
        seen.append(kw["arguments"])
        if len(seen) == 1:
            raise RuntimeError("primary node down")
        return {"data": {"response": "ok", "eval_count": 1}}

    res = run(_bare_router(dispatch_async).dispatch_inference(
        agent_id="t", prompt="p", priority=WorkloadPriority.INTERACTIVE_IDE,
        options={"temperature": 0.2}))
    assert res.status == "FALLBACK_OK"
    assert len(seen) == 2
    assert all(a["options"] == {"temperature": 0.2} for a in seen)


class _FakeAsyncClient:
    payloads: List[Dict[str, Any]] = []

    def __init__(self, *a, **kw) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None):
        _FakeAsyncClient.payloads.append(json)
        return SimpleNamespace(status_code=200, json=lambda: {"response": "ok"}, text="")


@pytest.mark.parametrize("options,expected", [
    ({"temperature": 0.0, "seed": 42}, {"temperature": 0.0, "seed": 42}),
    (None, None),
])
def test_payload_carries_options_only_when_given(monkeypatch, options, expected):
    import mcp_layer.mesh_router as mr
    monkeypatch.setattr(mr.httpx, "AsyncClient", _FakeAsyncClient)
    _FakeAsyncClient.payloads.clear()
    r = MeshRouter.__new__(MeshRouter)
    r.timeout_sec = 30.0
    run(r._execute_ollama_generate("http://127.0.0.1:11434", "qwen2.5-coder:7b", "p", options=options))
    payload = _FakeAsyncClient.payloads[0]
    assert payload.get("options") == expected
    assert payload["model"] == "qwen2.5-coder:7b" and payload["stream"] is False
