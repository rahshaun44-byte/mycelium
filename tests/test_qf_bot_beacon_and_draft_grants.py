"""Pixel telemetry beacon and draft-approval grants on qf-bot.

Beacon: the cockpit's heartbeat is a QF1-signed POST /api/v1/telemetry/beacon. Identity is the
signer, the `telemetry:beacon` grant is checked (denials audited, admits not), and 202 is
returned only after node_registry is durably written. /api/v1/telemetry/beacon/status reports
healthy / stale / missing / rejected from server-side evidence only.

Drafts: approve/discard require an explicit grant (draft:approve / draft:discard); a valid
signature alone no longer confers authority.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mcp_layer.qf_bot import bot_server

LOOPBACK = ("127.0.0.1", 50123)


def _client():
    return TestClient(bot_server.app, client=LOOPBACK)


@pytest.fixture(autouse=True)
def _clean_beacon_state():
    bot_server._BEACON_REJECTIONS.clear()
    yield
    bot_server._BEACON_REJECTIONS.clear()


@pytest.fixture
def signed_as_pixel(monkeypatch):
    monkeypatch.setattr(bot_server.device_auth, "verify", lambda *_a, **_k: "pixel-11-pro")


@pytest.fixture
def unsigned(monkeypatch):
    monkeypatch.setattr(bot_server.device_auth, "verify", lambda *_a, **_k: None)


@pytest.fixture
def registry(monkeypatch):
    writes = []
    monkeypatch.setattr(bot_server, "_upsert_node_registry", lambda **kw: writes.append(kw) or True)
    return writes


@pytest.fixture
def policy(monkeypatch):
    """Records evaluate_operation_authorization calls; allow/deny per operation."""
    calls = []
    granted = {"telemetry:beacon", "draft:approve", "draft:discard"}

    def evaluate(device_id, operation, **kwargs):
        calls.append({"device_id": device_id, "operation": operation, **kwargs})
        if operation in granted:
            return True, "ADMIT", {"owner_id": "rocky@qfx-pixel"}
        return False, "DENY: Unauthorized operation", {}

    monkeypatch.setattr(bot_server, "evaluate_operation_authorization", evaluate)
    return {"calls": calls, "granted": granted}


# ── beacon ──────────────────────────────────────────────────────────────────────────

def test_unsigned_beacon_is_refused_before_any_work(unsigned, registry, policy):
    for headers in ({}, {"X-Forwarded-For": "100.108.225.93"}):
        res = _client().post("/api/v1/telemetry/beacon", json={"node_id": "qfx-pixel"}, headers=headers)
        assert res.status_code == 401, res.text
    assert registry == [] and policy["calls"] == []


def test_unsigned_malformed_body_is_still_401_not_422(unsigned, registry, policy):
    res = _client().post("/api/v1/telemetry/beacon", content=b"not json",
                         headers={"content-type": "application/json"})
    assert res.status_code == 401


def test_signed_beacon_is_accepted_and_durably_recorded(signed_as_pixel, registry, policy):
    res = _client().post("/api/v1/telemetry/beacon",
                         json={"node_id": "qfx-pixel", "tailscale_ip": "100.108.225.93", "entropy_h": 0})
    assert res.status_code == 202, res.text
    body = res.json()
    assert body["status"] == "ACCEPTED" and body["node_id"] == "qfx-pixel"
    assert len(registry) == 1
    row = registry[0]
    assert row["node_id"] == "qfx-pixel"
    assert row["reported_ip"] == "100.108.225.93"
    assert row["hardware_verified"] is False
    assert row["last_seen_epoch"] == body["epoch"]
    [call] = policy["calls"]
    assert call["operation"] == "telemetry:beacon"
    assert call["signature_verified"] is True
    assert call["audit_admit"] is False


def test_identity_is_the_signer_not_the_body(signed_as_pixel, registry, policy):
    res = _client().post("/api/v1/telemetry/beacon", json={"node_id": "qfx-yoga"})
    assert res.status_code == 403
    assert registry == []
    status = _client().get("/api/v1/telemetry/beacon/status?node_id=qfx-pixel").json()
    assert status["last_rejection"]["status_code"] == 403


def test_beacon_without_grant_is_rejected_and_reported(signed_as_pixel, registry, policy, monkeypatch):
    policy["granted"].discard("telemetry:beacon")
    monkeypatch.setattr(bot_server, "_read_last_seen_epoch", lambda _n: None)
    res = _client().post("/api/v1/telemetry/beacon", json={})
    assert res.status_code == 403
    assert registry == []
    status = _client().get("/api/v1/telemetry/beacon/status").json()
    assert status["state"] == "rejected"
    assert "telemetry:beacon" in status["last_rejection"]["reason"]


def test_registry_failure_is_500_never_202(signed_as_pixel, policy, monkeypatch):
    monkeypatch.setattr(bot_server, "_upsert_node_registry", lambda **kw: False)
    res = _client().post("/api/v1/telemetry/beacon", json={})
    assert res.status_code == 500


def test_accepted_beacon_clears_previous_rejection(signed_as_pixel, registry, policy):
    _client().post("/api/v1/telemetry/beacon", json={"node_id": "qfx-yoga"})
    assert "qfx-pixel" in bot_server._BEACON_REJECTIONS
    assert _client().post("/api/v1/telemetry/beacon", json={}).status_code == 202
    assert "qfx-pixel" not in bot_server._BEACON_REJECTIONS


# ── status states ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("last_seen,rejection,expected", [
    (None, None, "missing"),
    (1000, None, "healthy"),
    (1000 - bot_server.BEACON_STALE_AFTER_S - 1, None, "stale"),
    (900, {"epoch": 950, "status_code": 403, "reason": "x"}, "rejected"),
    (None, {"epoch": 950, "status_code": 403, "reason": "x"}, "rejected"),
    (990, {"epoch": 950, "status_code": 403, "reason": "x"}, "healthy"),  # accepted after rejection
])
def test_beacon_state(last_seen, rejection, expected):
    assert bot_server.beacon_state(last_seen, rejection, 1000) == expected


def test_status_reports_server_evidence(monkeypatch):
    import time
    now = int(time.time())
    monkeypatch.setattr(bot_server, "_read_last_seen_epoch", lambda n: now - 5 if n == "qfx-pixel" else None)
    s = _client().get("/api/v1/telemetry/beacon/status?node_id=pixel-11-pro").json()
    assert s["node_id"] == "qfx-pixel" and s["state"] == "healthy" and 0 <= s["age_s"] <= 10
    assert _client().get("/api/v1/telemetry/beacon/status?node_id=g6pro").json()["state"] == "missing"


def test_status_db_failure_is_unknown_not_healthy(monkeypatch):
    def boom(_n):
        raise RuntimeError("db down")
    monkeypatch.setattr(bot_server, "_read_last_seen_epoch", boom)
    assert _client().get("/api/v1/telemetry/beacon/status").json()["state"] == "unknown"


def test_status_rejects_bad_node_id():
    assert _client().get("/api/v1/telemetry/beacon/status?node_id=../etc").status_code == 422


# ── drafts ──────────────────────────────────────────────────────────────────────────

@pytest.fixture
def drafts(monkeypatch):
    done = []

    async def approve(draft_id):
        done.append(("approve", draft_id))
        return {"status": "SUCCESS"}

    monkeypatch.setattr(bot_server.orchestrator.draft_queue, "approve_draft", approve)
    monkeypatch.setattr(bot_server.orchestrator.draft_queue, "discard_draft",
                        lambda d: done.append(("discard", d)) or {"status": "DISCARDED"})
    return done


@pytest.mark.parametrize("action,operation", [("approve", "draft:approve"), ("discard", "draft:discard")])
def test_signature_alone_no_longer_approves_drafts(signed_as_pixel, policy, drafts, action, operation):
    policy["granted"].discard(operation)
    res = _client().post(f"/api/drafts/AUTH-1/{action}")
    assert res.status_code == 403, res.text
    assert drafts == []
    assert [c["operation"] for c in policy["calls"]] == [operation]


@pytest.mark.parametrize("action,operation", [("approve", "draft:approve"), ("discard", "draft:discard")])
def test_granted_device_can_act_on_drafts(signed_as_pixel, policy, drafts, governance_audit_events, action, operation):
    res = _client().post(f"/api/drafts/AUTH-1/{action}")
    assert res.status_code == 200, res.text
    assert drafts == [(action, "AUTH-1")]
    allow = [e for e in governance_audit_events if e.get("requested_operation") == operation]
    assert allow and allow[-1]["metadata"] == {"resource_type": "draft"}


@pytest.mark.parametrize("action", ["approve", "discard"])
def test_unsigned_cannot_act_on_drafts(unsigned, policy, drafts, action):
    assert _client().post(f"/api/drafts/AUTH-1/{action}").status_code == 401
    assert drafts == [] and policy["calls"] == []


def test_role_no_longer_claims_full_authority(signed_as_pixel):
    data = _client().get("/api/device/role").json()
    assert data["policy"] == "OPERATION_GRANTS_REQUIRED"
    assert "FULL_AUTHORITY" not in str(data)
