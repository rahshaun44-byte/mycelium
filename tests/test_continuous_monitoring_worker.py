"""Unit tests for QuantumFlex Continuous Monitoring Worker & Outage Alert Engine."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from amara.dashboard import app
from src.commercial_engine import (
    CommercialEngine,
    CommercialFeature,
    CustomerRecord,
    SubscriptionPlan,
    SubscriptionRecord,
    SubscriptionStatus,
)
from src.continuous_monitoring_worker import (
    ContinuousMonitoringEngine,
    MonitoredTarget,
)


@pytest.fixture
def temp_db(tmp_path: Path):
    db_file = tmp_path / "test_commercial.db"
    return db_file


@pytest.fixture
def engines(temp_db: Path):
    comm = CommercialEngine(db_path=temp_db)
    monitor = ContinuousMonitoringEngine(db_path=temp_db, commercial_engine=comm)
    return comm, monitor


def test_schema_and_wal_initialization(temp_db: Path, engines):
    comm, monitor = engines
    conn = monitor._connect()
    try:
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode;")
        mode = cur.fetchone()[0]
        assert mode.lower() == "wal"

        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='customer_monitored_endpoints';")
        assert cur.fetchone() is not None

        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='customer_alert_history';")
        assert cur.fetchone() is not None
    finally:
        conn.close()


def test_target_addition_entitlement_gating(engines):
    comm, monitor = engines

    # 1. Unregistered customer -> rejected
    added = monitor.add_monitored_target(
        target_id="tgt_unregistered",
        customer_id="cust_nonexistent",
        rpc_url="https://mainnet.base.org",
        label="Base Primary",
        alert_email="test@example.com",
    )
    assert added is False

    # 2. Register customer but no active subscription -> rejected
    comm.register_customer(
        CustomerRecord(
            customer_id="cust_unpaid",
            email="unpaid@example.com",
            name="Unpaid User",
            created_at=time.time(),
        )
    )
    added_unpaid = monitor.add_monitored_target(
        target_id="tgt_unpaid",
        customer_id="cust_unpaid",
        rpc_url="https://mainnet.base.org",
        label="Base Primary",
        alert_email="unpaid@example.com",
    )
    assert added_unpaid is False

    # 3. Active Starter subscriber -> allowed
    comm.register_customer(
        CustomerRecord(
            customer_id="cust_paid",
            email="paid@example.com",
            name="Paid Subscriber",
            created_at=time.time(),
        )
    )
    comm.update_subscription(
        SubscriptionRecord(
            subscription_id="sub_paid_001",
            customer_id="cust_paid",
            plan=SubscriptionPlan.STARTER,
            status=SubscriptionStatus.ACTIVE,
            current_period_start=time.time(),
            current_period_end=time.time() + 86400,
        )
    )
    assert comm.check_entitlement("cust_paid", CommercialFeature.BASIC_MONITORING) is True

    added_paid = monitor.add_monitored_target(
        target_id="tgt_paid",
        customer_id="cust_paid",
        rpc_url="https://mainnet.base.org",
        label="Base Mainnet Primary",
        alert_email="paid@example.com",
        alert_webhook_url="https://discord.com/api/webhooks/dummy",
        check_interval_seconds=30,
    )
    assert added_paid is True

    # Retrieve and verify
    targets = monitor.get_customer_targets("cust_paid")
    assert len(targets) == 1
    t = targets[0]
    assert t.target_id == "tgt_paid"
    assert t.label == "Base Mainnet Primary"
    assert t.check_interval_seconds == 30
    assert t.is_active is True


def test_execute_single_check_and_alert_history(engines):
    comm, monitor = engines
    comm.register_customer(
        CustomerRecord(
            customer_id="cust_alert",
            email="alert@example.com",
            name="Alert Test",
            created_at=time.time(),
        )
    )
    comm.update_subscription(
        SubscriptionRecord(
            subscription_id="sub_alert_001",
            customer_id="cust_alert",
            plan=SubscriptionPlan.STARTER,
            status=SubscriptionStatus.ACTIVE,
            current_period_start=time.time(),
            current_period_end=time.time() + 86400,
        )
    )
    monitor.add_monitored_target(
        target_id="tgt_alert",
        customer_id="cust_alert",
        rpc_url="https://rpc.example.com",
        label="Degraded RPC",
        alert_email="alert@example.com",
    )
    target = monitor.get_customer_targets("cust_alert")[0]

    # Mock degraded RPC audit response (drift = 10 blocks)
    mock_audit = {
        "success": True,
        "latest_block": 1000000,
        "canonical_block": 1000010,
        "drift_blocks": 10,
        "latency_ms": 142.5,
        "verdict": "DEGRADED",
        "peer_count": 8,
    }

    with patch("src.free_health_checker.RpcHealthChecker.audit_rpc_endpoint", return_value=mock_audit):
        result = monitor.execute_single_check(target)
        assert result["verdict"] == "DEGRADED"

    # Verify updated target state
    updated_targets = monitor.get_customer_targets("cust_alert")
    assert updated_targets[0].last_status == "DEGRADED"
    assert updated_targets[0].last_block == 1000000
    assert updated_targets[0].last_latency_ms == 142.5
    assert updated_targets[0].last_checked_at is not None

    # Verify alert record in customer_alert_history
    conn = monitor._connect()
    try:
        cur = conn.cursor()
        cur.execute("SELECT customer_id, target_id, severity, alert_type, dispatch_status FROM customer_alert_history")
        row = cur.fetchone()
        assert row is not None
        assert row[0] == "cust_alert"
        assert row[1] == "tgt_alert"
        assert row[2] == "WARNING"
        assert row[3] == "CONSENSUS_DRIFT_OR_LATENCY"
        assert row[4] == "DISPATCHED"
    finally:
        conn.close()


def test_audit_suspends_unpaid_customer(engines):
    comm, monitor = engines
    comm.register_customer(
        CustomerRecord(
            customer_id="cust_churn",
            email="churn@example.com",
            name="Churned Customer",
            created_at=time.time(),
        )
    )
    comm.update_subscription(
        SubscriptionRecord(
            subscription_id="sub_churn_001",
            customer_id="cust_churn",
            plan=SubscriptionPlan.STARTER,
            status=SubscriptionStatus.ACTIVE,
            current_period_start=time.time(),
            current_period_end=time.time() + 86400,
        )
    )
    monitor.add_monitored_target(
        target_id="tgt_churn",
        customer_id="cust_churn",
        rpc_url="https://mainnet.base.org",
        label="Test Churn",
        alert_email="churn@example.com",
    )

    # Cancel customer's subscription
    comm.update_subscription(
        SubscriptionRecord(
            subscription_id="sub_churn_001",
            customer_id="cust_churn",
            plan=SubscriptionPlan.STARTER,
            status=SubscriptionStatus.CANCELLED,
            current_period_start=time.time() - 200,
            current_period_end=time.time() - 100,
        )
    )

    target = monitor.get_customer_targets("cust_churn")[0]
    res = monitor.execute_single_check(target)
    assert res["status"] == "SUSPENDED_UNPAID"

    # Check database status
    updated = monitor.get_customer_targets("cust_churn")[0]
    assert updated.is_active is False
    assert updated.last_status == "SUSPENDED_UNPAID"


def test_background_daemon_lifecycle(engines):
    comm, monitor = engines
    monitor.start_background_daemon(poll_interval=0.1)
    assert monitor._running is True
    assert monitor._worker_thread is not None
    assert monitor._worker_thread.is_alive()

    # Calling start again should be idempotent
    monitor.start_background_daemon(poll_interval=0.1)

    monitor.stop_background_daemon()
    assert monitor._running is False


def test_fastapi_client_portal_routes():
    client = TestClient(app)

    # Free checker page
    res_checker = client.get("/checker")
    assert res_checker.status_code == 200
    assert "Free Blockchain Health Checker" in res_checker.text

    # Unregistered customer dashboard
    res_dash_anon = client.get("/customer/dashboard?email=unknown_user@example.com")
    assert res_dash_anon.status_code == 200
    assert "No Active Subscription Found" in res_dash_anon.text

    # Registered active pilot client
    res_dash_pilot = client.get("/customer/dashboard?email=client_live_001@quantumflex.io")
    assert res_dash_pilot.status_code == 200
    assert "Client Portal" in res_dash_pilot.text
    assert "STARTER TIER ACTIVE" in res_dash_pilot.text
