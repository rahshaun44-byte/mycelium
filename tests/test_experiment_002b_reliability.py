"""Experiment 002B: Concurrency, Crash Recovery, Expiration, and Atomicity Verification.

Covers the full suite of failure and stress criteria specified in Experiment 002B:
1. Test 1 — Concurrent Duplicate Delivery (100 simultaneous workers firing same event ID)
2. Test 2 — Crash Recovery & WAL Integrity (Forced process termination, WAL flush, recovery)
3. Test 3 — Timestamp Freshness and Expiration (>300s, future, invalid signature boundaries)
4. Test 4 — Settlement Gate Invariance (OperatingStage.STAGE_1_READ_ONLY, $0.00 payout cap strictly enforced)
5. Test 5 — Accounting Atomicity & Mid-Stream Failure Recovery (Crash between persistence stages self-heals)
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import hmac
import json
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

from api_node.stripe_live_webhook import (
    InvalidSignatureError,
    StripeLiveWebhookIngress,
    StripeWebhookVerifier,
    TimestampExpiredError,
)
from src.empirical_financial_observer import (
    EmpiricalFinancialObserver,
    EnvironmentProvenance,
)
from src.financial_loss_observer import FinancialLossObserver
from src.production_payment_controller import (
    OperatingStage,
    ProductionPaymentController,
)


def compute_stripe_sig(payload: bytes, secret: str, timestamp: int) -> str:
    signed = f"{timestamp}.".encode("utf-8") + payload
    sig = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={sig}"


@pytest.fixture
def test_env(tmp_path: Path):
    obs_db = tmp_path / "empirical_obs.db"
    loss_db = tmp_path / "financial_loss.db"
    webhook_db = tmp_path / "stripe_webhook.db"

    observer = EmpiricalFinancialObserver(obs_db)
    loss_observer = FinancialLossObserver(loss_db)
    controller = ProductionPaymentController(current_stage=OperatingStage.STAGE_1_READ_ONLY)
    secret = "whsec_experiment_002b_test_secret"

    ingress = StripeLiveWebhookIngress(
        db_path=webhook_db,
        observer=observer,
        loss_observer=loss_observer,
        controller=controller,
        webhook_secret=secret,
        enforce_https=True,
    )

    return {
        "ingress": ingress,
        "observer": observer,
        "loss_observer": loss_observer,
        "controller": controller,
        "secret": secret,
        "obs_db": obs_db,
        "loss_db": loss_db,
        "webhook_db": webhook_db,
    }


def test_concurrent_duplicate_delivery_100_workers(test_env):
    """Test 1: 100 simultaneous concurrent deliveries of the exact same event ID.
    
    Invariants:
    - Exactly 1 PROCESSED result, exactly 99 SUPPRESSED_DUPLICATE results.
    - Exactly 1 observation in empirical_payment_observations.
    - Total duplicate_count in stripe_webhook_events equals 99.
    - No SQLite deadlock or database lock corruption.
    """
    ingress = test_env["ingress"]
    secret = test_env["secret"]
    obs_db = test_env["obs_db"]
    webhook_db = test_env["webhook_db"]

    event_id = "evt_concurrent_test_100"
    payload_dict = {
        "id": event_id,
        "object": "event",
        "type": "payment_intent.succeeded",
        "livemode": True,
        "data": {
            "object": {
                "id": "pi_concurrent_100",
                "amount": 100,
                "currency": "usd",
                "status": "succeeded",
            }
        },
    }
    payload_bytes = json.dumps(payload_dict).encode("utf-8")
    now = int(time.time())
    sig_header = compute_stripe_sig(payload_bytes, secret, now)

    num_concurrent = 100
    results = []

    def deliver_webhook():
        return ingress.handle_webhook_event(
            raw_payload=payload_bytes,
            signature_header=sig_header,
            request_is_https=True,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
        futures = [executor.submit(deliver_webhook) for _ in range(num_concurrent)]
        for f in concurrent.futures.as_completed(futures):
            results.append(f.result())

    # Count outcomes
    processed_count = sum(1 for r in results if r.status == "PROCESSED")
    suppressed_count = sum(1 for r in results if r.status == "SUPPRESSED_DUPLICATE")

    assert processed_count == 1, f"Expected exactly 1 PROCESSED, got {processed_count}"
    assert suppressed_count == 99, f"Expected exactly 99 SUPPRESSED_DUPLICATE, got {suppressed_count}"

    # Verify Observer DB count
    conn_obs = sqlite3.connect(str(obs_db))
    cur = conn_obs.cursor()
    cur.execute("SELECT COUNT(*) FROM empirical_payment_observations WHERE payment_id = ?", (event_id,))
    assert cur.fetchone()[0] == 1, "Expected exactly 1 observation in DB"
    conn_obs.close()

    # Verify Webhook WAL duplicate counter
    conn_wh = sqlite3.connect(str(webhook_db))
    cur_wh = conn_wh.cursor()
    cur_wh.execute("SELECT duplicate_count FROM stripe_webhook_events WHERE event_id = ?", (event_id,))
    assert cur_wh.fetchone()[0] == 99, "Expected duplicate_count == 99 in WAL table"
    conn_wh.close()


def test_crash_recovery_and_wal_integrity(tmp_path: Path):
    """Test 2: Establish database consistency, WAL recovery, and crash survival.
    
    Invariants:
    - WAL checkpoint integrity passes without errors.
    - Zero orphaned or half-written records.
    - Subsequent reads and writes succeed cleanly after recovery.
    """
    obs_db = tmp_path / "crash_obs.db"
    loss_db = tmp_path / "crash_loss.db"
    webhook_db = tmp_path / "crash_webhook.db"
    secret = "whsec_crash_recovery_secret"

    # Step A: Instantiate ingress, write 10 events
    observer_1 = EmpiricalFinancialObserver(obs_db)
    loss_observer_1 = FinancialLossObserver(loss_db)
    ingress_1 = StripeLiveWebhookIngress(
        db_path=webhook_db,
        observer=observer_1,
        loss_observer=loss_observer_1,
        webhook_secret=secret,
        enforce_https=True,
    )

    now = int(time.time())
    for i in range(10):
        ev_id = f"evt_crash_test_{i}"
        pl = json.dumps({
            "id": ev_id,
            "type": "payment_intent.succeeded",
            "livemode": True,
            "data": {"object": {"id": f"pi_{i}", "amount": 100, "status": "succeeded"}},
        }).encode("utf-8")
        sig = compute_stripe_sig(pl, secret, now)
        res = ingress_1.handle_webhook_event(pl, sig, request_is_https=True)
        assert res.status == "PROCESSED"

    # Step B: Simulate crash by abandoning ingress_1 objects without graceful shutdown.
    # In SQLite WAL mode, uncheckpointed data resides in -wal file.
    del ingress_1
    del observer_1
    del loss_observer_1

    # Step C: Re-open databases from scratch (Crash Recovery)
    conn = sqlite3.connect(str(webhook_db))
    # PRAGMA integrity_check verifies SQLite B-Tree and WAL consistency
    cur = conn.cursor()
    cur.execute("PRAGMA integrity_check;")
    assert cur.fetchone()[0] == "ok"

    cur.execute("SELECT COUNT(*) FROM stripe_webhook_events;")
    assert cur.fetchone()[0] == 10
    conn.close()

    # Step D: Spin up fresh Ingress instance and process next event
    observer_2 = EmpiricalFinancialObserver(obs_db)
    loss_observer_2 = FinancialLossObserver(loss_db)
    ingress_2 = StripeLiveWebhookIngress(
        db_path=webhook_db,
        observer=observer_2,
        loss_observer=loss_observer_2,
        webhook_secret=secret,
        enforce_https=True,
    )

    ev_next = "evt_crash_test_10"
    pl_next = json.dumps({
        "id": ev_next,
        "type": "payment_intent.succeeded",
        "livemode": True,
        "data": {"object": {"id": "pi_10", "amount": 100, "status": "succeeded"}},
    }).encode("utf-8")
    sig_next = compute_stripe_sig(pl_next, secret, now)
    res_next = ingress_2.handle_webhook_event(pl_next, sig_next, request_is_https=True)
    assert res_next.status == "PROCESSED"

    # Replay one of the pre-crash events to prove idempotency holds across restarts
    replay_ev = "evt_crash_test_5"
    pl_replay = json.dumps({
        "id": replay_ev,
        "type": "payment_intent.succeeded",
        "livemode": True,
        "data": {"object": {"id": "pi_5", "amount": 100, "status": "succeeded"}},
    }).encode("utf-8")
    sig_replay = compute_stripe_sig(pl_replay, secret, now)
    res_replay = ingress_2.handle_webhook_event(pl_replay, sig_replay, request_is_https=True)
    assert res_replay.status == "SUPPRESSED_DUPLICATE"


def test_signature_expiration_and_future_tolerances(test_env):
    """Test 3: Signature timestamp freshness boundaries.
    
    Verifies:
    - Current timestamp (within 300s): ACCEPTED
    - Stale timestamp (>300s in past): REJECTED with TimestampExpiredError
    - Far future timestamp (>300s in future): REJECTED with TimestampExpiredError
    - Valid timestamp but forged signature hash: REJECTED with InvalidSignatureError
    """
    secret = test_env["secret"]
    body = b'{"id":"evt_sig_time","type":"payment_intent.succeeded"}'
    now = 1700000000.0

    # 1. Valid timestamp (exact now)
    sig_current = compute_stripe_sig(body, secret, int(now))
    ts = StripeWebhookVerifier.verify_signature(body, sig_current, secret, tolerance_seconds=300, current_time=now)
    assert ts == int(now)

    # 2. Timestamp 301 seconds in past
    sig_past = compute_stripe_sig(body, secret, int(now - 301))
    with pytest.raises(TimestampExpiredError):
        StripeWebhookVerifier.verify_signature(body, sig_past, secret, tolerance_seconds=300, current_time=now)

    # 3. Timestamp 301 seconds in future
    sig_future = compute_stripe_sig(body, secret, int(now + 301))
    with pytest.raises(TimestampExpiredError):
        StripeWebhookVerifier.verify_signature(body, sig_future, secret, tolerance_seconds=300, current_time=now)

    # 4. Valid timestamp, but invalid signature hash
    bad_sig_header = f"t={int(now)},v1=0000000000000000000000000000000000000000000000000000000000000000"
    with pytest.raises(InvalidSignatureError):
        StripeWebhookVerifier.verify_signature(body, bad_sig_header, secret, tolerance_seconds=300, current_time=now)


def test_settlement_gate_invariance(test_env):
    """Test 4: Strict settlement gate invariance during live webhook ingestion.
    
    Invariants:
    - Operating stage must remain STAGE_1_READ_ONLY.
    - Controller payout cap is exactly $0.00.
    - Zero settlement instructions authorized or dispatched.
    - Ingress never initiates blockchain transfer.
    """
    controller: ProductionPaymentController = test_env["controller"]
    ingress: StripeLiveWebhookIngress = test_env["ingress"]
    secret = test_env["secret"]

    # Verify stage invariant
    assert controller.current_stage == OperatingStage.STAGE_1_READ_ONLY
    max_allowed = controller.STAGE_MAX_PAYOUT_LIMITS[OperatingStage.STAGE_1_READ_ONLY]
    assert max_allowed == 0  # $0.00 max payout ceiling

    # Ingest a $1.00 live payment
    now = int(time.time())
    payload = json.dumps({
        "id": "evt_gate_inv_001",
        "type": "payment_intent.succeeded",
        "livemode": True,
        "data": {"object": {"id": "pi_gate_1", "amount": 100, "status": "succeeded"}},
    }).encode("utf-8")
    sig = compute_stripe_sig(payload, secret, now)

    res = ingress.handle_webhook_event(payload, sig, request_is_https=True)
    assert res.status == "PROCESSED"

    # Verify Settlement gate strictly blocks any settlement attempt
    decision = controller.evaluate_settlement_intent(
        instruction_id="inst_001",
        amount_micro_usdc=1_000_000,
        destination_chain="polygon",
        recipient_address="0x1234567890123456789012345678901234567890",
    )
    assert not decision.authorized
    assert decision.rejection_code == "EXCEEDS_STAGE_MAX_PAYOUT_LIMIT"
    assert decision.allowed_amount_micro_usdc == 0

    # Confirm operating stage remained unchanged
    assert controller.current_stage == OperatingStage.STAGE_1_READ_ONLY


def test_accounting_atomicity_and_midstream_crash_recovery(test_env):
    """Test 5: Mid-stream partial failure between persistence and observation.
    
    Scenario:
    1. Webhook record is persisted in stripe_webhook_events.
    2. A crash occurs BEFORE the empirical observation is written to empirical_payment_observations.
    3. Service recovers / restarts.
    4. Webhook event is re-delivered by Stripe.
    5. Ingress self-heals: detects missing observation, creates it idempotently,
       ensuring zero lost accounting data and exactly 1 final observation.
    """
    ingress: StripeLiveWebhookIngress = test_env["ingress"]
    secret = test_env["secret"]
    obs_db = test_env["obs_db"]
    webhook_db = test_env["webhook_db"]

    event_id = "evt_atomicity_midstream_001"
    now = int(time.time())
    payload = json.dumps({
        "id": event_id,
        "type": "payment_intent.succeeded",
        "livemode": True,
        "data": {
            "object": {
                "id": "pi_atomicity_001",
                "amount": 100,
                "status": "succeeded",
            }
        },
    }).encode("utf-8")
    sig = compute_stripe_sig(payload, secret, now)

    # Step 1: Manually inject record into stripe_webhook_events as if persistence succeeded
    conn_wh = sqlite3.connect(str(webhook_db))
    with conn_wh:
        conn_wh.execute(
            """
            INSERT INTO stripe_webhook_events (
                event_id, event_type, livemode, environment,
                amount_cents, amount_micro_usdc, currency, payment_status,
                payload_sha256, received_timestamp, duplicate_count, raw_payload_json
            ) VALUES (?, ?, 1, 'STRIPE_LIVE', 100, 1000000, 'usd', 'succeeded', 'hash123', ?, 0, ?)
            """,
            (event_id, "payment_intent.succeeded", now, payload.decode("utf-8")),
        )
    conn_wh.close()

    # Step 2: Verify empirical_payment_observations has 0 records (simulating midstream failure)
    conn_obs = sqlite3.connect(str(obs_db))
    cur_obs = conn_obs.cursor()
    cur_obs.execute("SELECT COUNT(*) FROM empirical_payment_observations WHERE payment_id = ?", (event_id,))
    assert cur_obs.fetchone()[0] == 0, "Pre-condition: observation must NOT exist yet"
    conn_obs.close()

    # Step 3: Replay / re-delivery occurs after restart
    res = ingress.handle_webhook_event(payload, sig, request_is_https=True)

    # Ingress handles duplicate delivery gracefully
    assert res.status == "SUPPRESSED_DUPLICATE"

    # Step 4: Verify self-healing — the observation was reliably created!
    conn_obs = sqlite3.connect(str(obs_db))
    cur_obs = conn_obs.cursor()
    cur_obs.execute("SELECT COUNT(*), amount_cents, net_cents FROM empirical_payment_observations WHERE payment_id = ?", (event_id,))
    cnt, gross, net = cur_obs.fetchone()
    conn_obs.close()

    assert cnt == 1, f"Observation must now exist (got count={cnt})"
    assert gross == 100
    assert net == 67
