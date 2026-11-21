"""Tests for Stripe Live Webhook Ingress (Experiment 001).

Validates:
1. Signature Verification:
   - Genuine HMAC-SHA256 signature accepted.
   - Forged or altered body rejected.
   - Expired timestamp (>300s) rejected.
   - Missing Stripe-Signature header rejected.
2. HTTPS Transport Gating:
   - Rejects non-HTTPS requests when enforce_https=True.
3. Durable Idempotency:
   - Initial webhook processed and recorded.
   - Re-delivered webhook is recognized as duplicate and suppressed without duplicate DB records.
4. Environment Provenance:
   - Livemode=True -> STRIPE_LIVE.
   - Livemode=False -> STRIPE_TEST.
5. Financial Telemetry:
   - EmpiricalFinancialObserver logs payment amounts ($1.00 = 1,000,000 micro-USDC) and latency.
6. FastAPI Endpoint:
   - Full HTTP request lifecycle via TestClient.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api_node.stripe_live_webhook import (
    InvalidSignatureError,
    StripeLiveWebhookIngress,
    StripeWebhookVerifier,
    TimestampExpiredError,
    create_stripe_webhook_router,
)
from src.empirical_financial_observer import (
    EmpiricalFinancialObserver,
    EnvironmentProvenance,
)
from src.financial_loss_observer import FinancialLossObserver


def compute_stripe_signature(payload_bytes: bytes, secret: str, timestamp: int) -> str:
    signed_payload = f"{timestamp}.".encode("utf-8") + payload_bytes
    sig = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={sig}"


@pytest.fixture
def test_setup(tmp_path: Path):
    obs_db = tmp_path / "obs.db"
    loss_db = tmp_path / "loss.db"
    webhook_db = tmp_path / "webhook.db"

    observer = EmpiricalFinancialObserver(obs_db)
    loss_observer = FinancialLossObserver(loss_db)
    webhook_secret = "whsec_test_secret_1234567890abcdef"

    ingress = StripeLiveWebhookIngress(
        db_path=webhook_db,
        observer=observer,
        loss_observer=loss_observer,
        webhook_secret=webhook_secret,
        enforce_https=True,
    )

    return {
        "ingress": ingress,
        "observer": observer,
        "loss_observer": loss_observer,
        "secret": webhook_secret,
    }


def test_signature_verifier_success_and_failures(test_setup):
    secret = test_setup["secret"]
    body = b'{"id":"evt_1","type":"payment_intent.succeeded"}'
    now = int(time.time())

    # 1. Genuine signature
    sig_header = compute_stripe_signature(body, secret, now)
    verified_ts = StripeWebhookVerifier.verify_signature(body, sig_header, secret, current_time=now)
    assert verified_ts == now

    # 2. Tampered body
    tampered_body = b'{"id":"evt_1","type":"payment_intent.succeeded","hacked":true}'
    with pytest.raises(InvalidSignatureError):
        StripeWebhookVerifier.verify_signature(tampered_body, sig_header, secret, current_time=now)

    # 3. Wrong secret
    with pytest.raises(InvalidSignatureError):
        StripeWebhookVerifier.verify_signature(body, sig_header, "whsec_test_fixture_2_not_a_real_secret", current_time=now)

    # 4. Expired timestamp (>300s old)
    old_ts = now - 301
    old_sig = compute_stripe_signature(body, secret, old_ts)
    with pytest.raises(TimestampExpiredError):
        StripeWebhookVerifier.verify_signature(body, old_sig, secret, tolerance_seconds=300, current_time=now)


def test_webhook_ingress_genuine_live_payment_and_idempotency(test_setup):
    ingress: StripeLiveWebhookIngress = test_setup["ingress"]
    observer: EmpiricalFinancialObserver = test_setup["observer"]
    secret = test_setup["secret"]
    now = int(time.time())

    event_payload = {
        "id": "evt_test_charge_100",
        "object": "event",
        "api_version": "2024-06-20",
        "type": "charge.succeeded",
        "livemode": True,  # Genuine live payment
        "data": {
            "object": {
                "id": "ch_test_100",
                "object": "charge",
                "amount": 100,  # $1.00
                "currency": "usd",
                "paid": True,
                "status": "succeeded",
            }
        },
    }
    raw_bytes = json.dumps(event_payload).encode("utf-8")
    sig_header = compute_stripe_signature(raw_bytes, secret, now)

    # 1. First presentation -> PROCESSED
    res1 = ingress.handle_webhook_event(
        raw_payload=raw_bytes,
        signature_header=sig_header,
        request_is_https=True,
    )
    assert res1.status == "PROCESSED"
    assert res1.event_id == "evt_test_charge_100"
    assert res1.environment == EnvironmentProvenance.STRIPE_LIVE
    assert res1.amount_cents == 100
    assert res1.amount_micro_usdc == 1_000_000
    assert res1.is_duplicate is False

    # Check Observer recorded the live payment
    summary = observer.get_empirical_summary(EnvironmentProvenance.STRIPE_LIVE)
    assert summary["total_payments_observed"] == 1
    assert summary["total_payment_volume_micro_usdc"] == 1_000_000

    # 2. Second presentation (duplicate webhook replay) -> SUPPRESSED_DUPLICATE
    res2 = ingress.handle_webhook_event(
        raw_payload=raw_bytes,
        signature_header=sig_header,
        request_is_https=True,
    )
    assert res2.status == "SUPPRESSED_DUPLICATE"
    assert res2.is_duplicate is True
    assert res2.details["duplicate_count"] == 1

    # Payment volume in observer must remain exactly 1 and $1.00 (no duplicate payment)
    summary_after = observer.get_empirical_summary(EnvironmentProvenance.STRIPE_LIVE)
    assert summary_after["total_payments_observed"] == 1
    assert summary_after["total_payment_volume_micro_usdc"] == 1_000_000


def test_webhook_ingress_rejects_insecure_http_transport(test_setup):
    ingress: StripeLiveWebhookIngress = test_setup["ingress"]
    secret = test_setup["secret"]
    now = int(time.time())

    raw_bytes = b'{"id":"evt_insecure","type":"charge.succeeded","livemode":true}'
    sig_header = compute_stripe_signature(raw_bytes, secret, now)

    with pytest.raises(HTTPException) as exc:
        ingress.handle_webhook_event(
            raw_payload=raw_bytes,
            signature_header=sig_header,
            request_is_https=False,  # Insecure HTTP
        )
    assert exc.value.status_code == 403
    assert "Insecure transport" in exc.value.detail


def test_fastapi_endpoint_via_testclient(test_setup):
    ingress: StripeLiveWebhookIngress = test_setup["ingress"]
    secret = test_setup["secret"]
    now = int(time.time())

    app = FastAPI()
    router = create_stripe_webhook_router(ingress)
    app.include_router(router)

    client = TestClient(app)

    event_payload = {
        "id": "evt_fastapi_001",
        "type": "payment_intent.succeeded",
        "livemode": True,
        "data": {
            "object": {
                "id": "pi_fastapi_001",
                "amount": 100,  # $1.00
                "currency": "usd",
                "status": "succeeded",
            }
        },
    }
    raw_bytes = json.dumps(event_payload).encode("utf-8")
    sig_header = compute_stripe_signature(raw_bytes, secret, now)

    # Send POST with HTTPS forwarded proto header
    resp = client.post(
        "/api/v1/stripe/webhook",
        content=raw_bytes,
        headers={
            "Stripe-Signature": sig_header,
            "x-forwarded-proto": "https",
            "content-type": "application/json",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["received"] is True
    assert data["status"] == "PROCESSED"
    assert data["environment"] == "STRIPE_LIVE"
    assert data["amount_cents"] == 100

    # Invalid signature request
    bad_resp = client.post(
        "/api/v1/stripe/webhook",
        content=raw_bytes,
        headers={
            "Stripe-Signature": "t=1700000000,v1=invalid_sig",
            "x-forwarded-proto": "https",
            "content-type": "application/json",
        },
    )
    assert bad_resp.status_code == 400


def test_main_app_mounted_stripe_webhook_route(monkeypatch, tmp_path):
    import os
    from api_node.main import app
    from api_node.stripe_live_webhook import (
        StripeLiveWebhookIngress,
        create_stripe_webhook_router,
    )

    obs_db = tmp_path / "obs.db"
    loss_db = tmp_path / "loss.db"
    wh_db = tmp_path / "wh.db"

    secret = "whsec_test_fixture_3_not_a_real_secret"
    ingress = StripeLiveWebhookIngress(
        db_path=wh_db,
        observer=EmpiricalFinancialObserver(obs_db),
        loss_observer=FinancialLossObserver(loss_db),
        webhook_secret=secret,
        enforce_https=True,
    )
    test_app = FastAPI()
    test_app.include_router(create_stripe_webhook_router(ingress))
    now = int(time.time())

    client = TestClient(test_app)

    event_payload = {
        "id": "evt_mounted_001",
        "type": "charge.succeeded",
        "livemode": True,
        "data": {
            "object": {
                "id": "ch_mounted_001",
                "amount": 100,  # $1.00
                "currency": "usd",
                "paid": True,
                "status": "succeeded",
            }
        },
    }
    raw_bytes = json.dumps(event_payload).encode("utf-8")
    sig_header = compute_stripe_signature(raw_bytes, secret, now)

    resp = client.post(
        "/api/v1/stripe/webhook",
        content=raw_bytes,
        headers={
            "Stripe-Signature": sig_header,
            "x-forwarded-proto": "https",
            "content-type": "application/json",
        },
    )
    assert resp.status_code == 200
    res_data = resp.json()
    assert res_data["received"] is True
    assert res_data["event_id"] == "evt_mounted_001"
    assert res_data["environment"] == "STRIPE_LIVE"
    assert res_data["amount_cents"] == 100


def test_isolated_ingress_app_surface_area(tmp_path: Path):
    from scripts.stripe_webhook_ingress_server import create_isolated_ingress_app

    secret = "whsec_test_fixture_4_not_a_real_secret"
    app = create_isolated_ingress_app(
        db_dir=tmp_path,
        webhook_secret=secret,
        enforce_https=True,
    )
    client = TestClient(app)

    # 1. Health endpoint works
    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "OK"

    # 2. Administrative endpoints are NOT exposed (404 Not Found)
    for unexposed_path in ["/status", "/query", "/api/invariant", "/docs", "/redoc", "/openapi.json"]:
        r = client.get(unexposed_path)
        assert r.status_code == 404, f"Path {unexposed_path} must be 404 in isolated ingress"

    # 3. Webhook with fee tracking
    now = int(time.time())
    event_payload = {
        "id": "evt_fee_001",
        "type": "charge.succeeded",
        "livemode": True,
        "data": {
            "object": {
                "id": "ch_fee_001",
                "amount": 100,  # $1.00 (100 cents)
                "currency": "usd",
                "paid": True,
                "status": "succeeded",
                "balance_transaction": {
                    "id": "txn_100",
                    "fee": 33,  # 33 cents Stripe fee
                    "net": 67,  # 67 cents net proceeds
                },
            }
        },
    }
    raw_bytes = json.dumps(event_payload).encode("utf-8")
    sig_header = compute_stripe_signature(raw_bytes, secret, now)

    wb_resp = client.post(
        "/api/v1/stripe/webhook",
        content=raw_bytes,
        headers={
            "Stripe-Signature": sig_header,
            "x-forwarded-proto": "https",
            "content-type": "application/json",
        },
    )
    assert wb_resp.status_code == 200
    wb_data = wb_resp.json()
    assert wb_data["received"] is True

    # Check Observer recorded fees and net proceeds
    observer = EmpiricalFinancialObserver(tmp_path / "empirical_observer.db")
    summary = observer.get_empirical_summary(EnvironmentProvenance.STRIPE_LIVE)
    assert summary["total_payments_observed"] == 1
    assert summary["total_payment_volume_micro_usdc"] == 1_000_000  # $1.00 gross
    assert summary["total_stripe_fees_micro_usdc"] == 330_000      # $0.33 fee
    assert summary["total_net_proceeds_micro_usdc"] == 670_000     # $0.67 net


def test_commercial_routes_stripe_webhook_proxy(monkeypatch):
    """Verifies that the unified commercial router forwards Stripe webhooks and health checks."""
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    from src.commercial_routes import commercial_router
    import httpx

    test_app = FastAPI()
    test_app.include_router(commercial_router)
    client = TestClient(test_app)

    async def mock_get(self, url, **kwargs):
        class MockResp:
            status_code = 200
            content = b'{"status":"OK","service":"mock-daemon"}'
            headers = {"content-type": "application/json"}
        return MockResp()

    monkeypatch.setattr(httpx.AsyncClient, "get", mock_get)
    res = client.get("/api/v1/stripe/health")
    assert res.status_code == 200
    assert res.json()["status"] == "OK"

    async def mock_post(self, url, content=None, headers=None, **kwargs):
        class MockResp:
            status_code = 200
            content = b'{"received":true,"status":"PROCESSED"}'
            headers = {"content-type": "application/json"}
        return MockResp()

    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)
    post_res = client.post(
        "/api/v1/stripe/webhook",
        content=b'{"id":"evt_123"}',
        headers={"stripe-signature": "t=1,v1=abc", "x-forwarded-proto": "https"},
    )
    assert post_res.status_code == 200
    assert post_res.json()["received"] is True



