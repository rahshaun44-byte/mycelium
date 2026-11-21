"""require_device_operation must authenticate by signature, never by transport address.

In production qf-bot listens on 127.0.0.1:9001 behind `tailscale serve`, so every tailnet
caller arrives from loopback, and loopback is trusted to supply X-Forwarded-For. Mapping
127.0.0.1 -> qfx-yoga or an X-Forwarded-For value -> qfx-pixel, and then telling the policy
layer signature_verified=True, let an unsigned caller pass the policy's signature check.
These tests use the real loopback client address (the default TestClient host "testclient"
maps to no device and hid the problem).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mcp_layer.qf_bot import bot_server

LOOPBACK = ("127.0.0.1", 50123)


@pytest.fixture
def grant_everything(monkeypatch):
    """Policy that would allow any operation, so only authentication can stop a request."""
    calls = []

    def authorize(device_id, operation, **kwargs):
        calls.append({"device_id": device_id, "operation": operation, **kwargs})
        return True, "ALLOW", {"owner_id": "owner-1"}

    monkeypatch.setattr(bot_server, "evaluate_operation_authorization", authorize)
    monkeypatch.setattr(bot_server, "record_governance_audit", lambda **_kw: True)
    return calls


@pytest.fixture
def no_valid_signature(monkeypatch):
    monkeypatch.setattr(bot_server.device_auth, "verify", lambda *_a, **_k: None)


def _client():
    return TestClient(bot_server.app, client=LOOPBACK)


@pytest.mark.parametrize("headers", [
    {},                                          # plain local process / serve TCP forward
    {"X-Forwarded-For": "100.108.225.93"},      # forged Pixel identity
    {"X-Forwarded-For": "127.0.0.1"},           # forged host identity
    {"X-Real-IP": "100.108.225.93"},
])
def test_unsigned_loopback_caller_cannot_read_history(grant_everything, no_valid_signature, headers):
    res = _client().get("/api/history", headers=headers)
    assert res.status_code == 401, res.text
    assert grant_everything == [], "policy must not even be consulted for an unauthenticated caller"


def test_unsigned_loopback_caller_cannot_hardstop(grant_everything, no_valid_signature, monkeypatch):
    handled = []

    async def handle_message(*a, **k):
        handled.append((a, k))
        return {"reply": "stopped"}

    monkeypatch.setattr(bot_server.orchestrator, "handle_message", handle_message)
    for headers in ({}, {"X-Forwarded-For": "100.108.225.93"}):
        res = _client().post("/api/chat", json={"message": "/hardstop"}, headers=headers)
        assert res.status_code == 401, res.text
    assert handled == []
    assert grant_everything == []


def test_unsigned_loopback_caller_cannot_delete_conversation(grant_everything, no_valid_signature):
    res = _client().delete("/api/conversations/123", headers={"X-Forwarded-For": "100.108.225.93"})
    assert res.status_code == 401, res.text
    assert grant_everything == []


def test_signed_caller_reaches_policy_with_truthful_flags(grant_everything, monkeypatch):
    monkeypatch.setattr(bot_server.device_auth, "verify", lambda *_a, **_k: "qfx-pixel")
    monkeypatch.setattr(bot_server, "ContextStore", lambda: _EmptyStore())
    res = _client().get("/api/history")
    assert res.status_code == 200, res.text
    assert len(grant_everything) == 1
    call = grant_everything[0]
    assert call["device_id"] == "qfx-pixel"
    assert call["signature_verified"] is True
    assert call["authenticated"] is True


class _EmptyStore:
    def latest_conversation_id(self, *_a, **_k):
        return None

    def history(self, *_a, **_k):
        return []

    def __getattr__(self, _name):
        return lambda *_a, **_k: []


# =====================================================================================
# Fix 2: previously open or unsigned-authority routes
# =====================================================================================

FORGED = [{}, {"X-Forwarded-For": "100.108.225.93"}, {"X-Forwarded-For": "127.0.0.1"}]


@pytest.fixture
def side_effects(monkeypatch):
    """Records whether any gated handler actually did its work."""
    hits = []

    class _Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, *a, **k): hits.append(("db", a[0][:30] if a else ""))
        def fetchone(self): return ("PENDING",)

    class _Conn:
        def cursor(self): return _Cur()
        def commit(self): hits.append(("db", "commit"))
        def rollback(self): pass

    monkeypatch.setattr(bot_server.orchestrator, "_get_db", lambda: _Conn(), raising=False)
    monkeypatch.setattr(bot_server, "evaluate_all_invariants",
                        lambda **k: hits.append(("invariants", k)) or {"all_allowed": True})

    def no_network(*a, **k):
        hits.append(("athena", None))
        raise OSError("network disabled in test")

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    return hits


GATED = [
    ("post", "/api/tasks", {"directive": "rotate logs", "assigned_to": "amara"}),
    ("post", "/api/tasks/1/cancel", {"reason": "x"}),
    ("post", "/api/agents/message", {"from_agent": "amara", "to_agent": "athena", "message": "hi"}),
    ("post", "/api/invariant/run", None),
    ("post", "/api/athena/query", {"query": "status?"}),
]


@pytest.mark.parametrize("method,path,body", GATED)
@pytest.mark.parametrize("headers", FORGED)
def test_unsigned_callers_cannot_reach_gated_routes(grant_everything, no_valid_signature, side_effects,
                                                    method, path, body, headers):
    res = getattr(_client(), method)(path, json=body, headers=headers)
    assert res.status_code == 401, (path, res.status_code, res.text)
    assert side_effects == [], f"{path} did work for an unsigned caller: {side_effects}"
    assert grant_everything == []


@pytest.mark.parametrize("path,body,operation", [
    ("/api/tasks", {"directive": "rotate logs", "assigned_to": "amara"}, "task:create"),
    ("/api/tasks/1/cancel", {"reason": "x"}, "task:cancel"),
    ("/api/agents/message", {"from_agent": "amara", "to_agent": "athena", "message": "hi"}, "agent:message"),
])
def test_signed_device_still_needs_an_operation_grant(monkeypatch, side_effects, path, body, operation):
    monkeypatch.setattr(bot_server.device_auth, "verify", lambda *_a, **_k: "qfx-pixel")
    seen = []

    def deny(device_id, op, **kwargs):
        seen.append(op)
        return False, "DENY: Unauthorized operation", {}

    monkeypatch.setattr(bot_server, "evaluate_operation_authorization", deny)
    res = _client().post(path, json=body)
    assert res.status_code == 403, res.text
    assert seen == [operation]
    assert side_effects == []


def test_signed_device_can_run_invariant_audit(monkeypatch, side_effects):
    monkeypatch.setattr(bot_server.device_auth, "verify", lambda *_a, **_k: "qfx-pixel")
    res = _client().post("/api/invariant/run")
    assert res.status_code == 200, res.text
    assert [h[0] for h in side_effects] == ["invariants"]


def test_signed_device_reaches_athena(monkeypatch, side_effects):
    monkeypatch.setattr(bot_server.device_auth, "verify", lambda *_a, **_k: "qfx-pixel")
    _client().post("/api/athena/query", json={"query": "status?"})
    assert ("athena", None) in side_effects, "signed request should reach the Athena call"


# =====================================================================================
# Fix 3: transport address is never an identity
# =====================================================================================

@pytest.mark.parametrize("headers", FORGED + [{"X-Real-IP": "100.108.225.93"}])
def test_resolver_ignores_transport_address(no_valid_signature, headers):
    captured = {}

    @bot_server.app.get("/__test_resolve")
    async def _probe(request: bot_server.Request):
        h = {k.lower(): v for k, v in request.headers.items()}
        captured["id"] = bot_server.resolve_request_device_id(request, h, b"", require_signature=False)
        captured["peer"] = bot_server._socket_peer_ip(request)
        return {}

    try:
        _client().get("/__test_resolve", headers=headers)
    finally:
        bot_server.app.router.routes = [r for r in bot_server.app.router.routes
                                        if getattr(r, "path", "") != "/__test_resolve"]
    assert captured["id"] is None, "loopback / forwarded headers must not yield a device identity"
    assert captured["peer"] == "127.0.0.1", "peer address comes from the socket, not a header"


# =====================================================================================
# Fix 4: the role endpoint says how the caller was authenticated
# =====================================================================================

@pytest.mark.parametrize("headers", FORGED)
def test_unsigned_role_is_observer(no_valid_signature, headers):
    data = _client().get("/api/device/role", headers=headers).json()
    assert data["can_mutate"] is False
    assert data["authenticated_by"] == "none"
    assert data["role"] != "CHIEF_ARCHITECT"


def test_signed_role_reports_signature_authentication(monkeypatch):
    monkeypatch.setattr(bot_server.device_auth, "verify", lambda *_a, **_k: "qfx-pixel")
    data = _client().get("/api/device/role").json()
    assert data["node_id"] == "qfx-pixel"
    assert data["can_mutate"] is True
    assert data["authenticated_by"] == "device_signature"
    assert "signature" in data["authority"].lower()
    assert "wireguard" not in data["authority"].lower() and "tailnet" not in data["authority"].lower()
