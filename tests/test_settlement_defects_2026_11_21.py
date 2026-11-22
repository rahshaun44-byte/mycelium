"""Regression tests for settlement defects found 2026-11-21.

1. Amount scaling must be exact (Decimal) and reject sub-micro precision.
2. Re-opening the store must never rebind an existing intent's fingerprint.
3. Reconciliation must not report CONFIRMED over a terminal FAILED intent, and
   must not confirm a gateway response whose amount/recipient/key disagree.
"""
import importlib
import os

import pytest

import api_node.circle_usdc_settlement as c
from api_node.circle_usdc_settlement import (
    DurableIdempotencyStore,
    SettlementIntentState as S,
    reconcile_ambiguous_gateway_outcome,
    scale_to_micro_usdc,
    scale_to_native_usdc_wei,
)

RECIP = "0x" + "11" * 20


# --- 1. exact scaling -------------------------------------------------------
@pytest.mark.parametrize("value,expected", [
    ("1", 1_000_000), ("25.50", 25_500_000), ("0.000001", 1), (1.0, 1_000_000),
    (0.1, 100_000), ("9007199254.740993", 9_007_199_254_740_993),
])
def test_scale_is_exact(value, expected):
    assert scale_to_micro_usdc(value) == expected


@pytest.mark.parametrize("value", ["1.0000005", "0.0000015", "0.1234567"])
def test_scale_rejects_sub_micro_precision(value):
    with pytest.raises(ValueError, match="precision"):
        scale_to_micro_usdc(value)


@pytest.mark.parametrize("value", ["nan", "inf", "-1", True, None, "1e400"])
def test_scale_rejects_non_finite_negative_and_bool(value):
    with pytest.raises(ValueError):
        scale_to_micro_usdc(value)


def test_native_wei_scaling_is_exact():
    assert scale_to_native_usdc_wei("1.000000000000000001") == 10**18 + 1
    with pytest.raises(ValueError, match="precision"):
        scale_to_native_usdc_wei("0.0000000000000000001")


# --- 2. no fingerprint rebinding on reopen ---------------------------------
def test_reopen_under_new_wallet_does_not_rebind_intent(tmp_path, monkeypatch):
    db = tmp_path / "idem.db"
    store = DurableIdempotencyStore(db)
    key, is_new, _ = store.get_or_create("blk::0", RECIP, 1_000_000, source_wallet_id="wallet-A")
    assert is_new

    store2 = DurableIdempotencyStore(db)  # _init_db runs again
    with pytest.raises(c.PayloadMismatchError):
        store2.get_or_create("blk::0", RECIP, 1_000_000, source_wallet_id="wallet-B")
    same, is_new2, _ = store2.get_or_create("blk::0", RECIP, 1_000_000, source_wallet_id="wallet-A")
    assert same == key and not is_new2


def test_legacy_empty_fingerprint_is_still_backfilled(tmp_path):
    db = tmp_path / "idem.db"
    store = DurableIdempotencyStore(db)
    store.get_or_create("blk::9", RECIP, 2_000_000)
    conn = store._get_connection()
    conn.execute("UPDATE settlement_idempotency_keys SET payload_fingerprint = '' WHERE intent_key = 'blk::9'")
    conn.commit(); conn.close()
    DurableIdempotencyStore(db)
    conn = store._get_connection()
    fp = conn.execute("SELECT payload_fingerprint FROM settlement_idempotency_keys WHERE intent_key='blk::9'").fetchone()[0]
    conn.close()
    assert fp == DurableIdempotencyStore.compute_fingerprint(RECIP, 2_000_000)


# --- 3. reconciliation -------------------------------------------------------
def _intent(store, ik="blk::1", amount=5_000_000, to=S.RECONCILIATION_REQUIRED):
    key, _, _ = store.get_or_create(ik, RECIP, amount)
    store.transition_state(ik, S.INTENT_PERSISTED, S.REQUEST_SUBMITTED)
    if to != S.REQUEST_SUBMITTED:
        store.transition_state(ik, S.REQUEST_SUBMITTED, to)
    return key


def test_reconcile_never_reports_confirmed_over_terminal_failed(tmp_path):
    store = DurableIdempotencyStore(tmp_path / "r.db")
    key = _intent(store, to=S.FAILED)
    r = reconcile_ambiguous_gateway_outcome("blk::1", key, lambda k: {"status": "COMPLETE", "id": "tx1"}, store)
    assert store.get_intent("blk::1")["status"] == "FAILED"
    assert r["reconciled"] is False and r["status"] != "CONFIRMED"


@pytest.mark.parametrize("bad", [
    {"amount_micro_usdc": 999},
    {"amount": "4.99"},
    {"destinationAddress": "0x" + "ee" * 20},
    {"idempotencyKey": "not-our-key"},
])
def test_reconcile_rejects_mismatched_confirmation(tmp_path, bad):
    store = DurableIdempotencyStore(tmp_path / "r.db")
    key = _intent(store)
    resp = {"status": "CONFIRMED", "tx_hash": "0xabc", **bad}
    r = reconcile_ambiguous_gateway_outcome("blk::1", key, lambda k: resp, store)
    assert r["reconciled"] is False
    assert store.get_intent("blk::1")["status"] == "RECONCILIATION_REQUIRED"


def test_reconcile_confirms_matching_response_from_request_submitted(tmp_path):
    store = DurableIdempotencyStore(tmp_path / "r.db")
    key = _intent(store, to=S.REQUEST_SUBMITTED)
    resp = {"status": "COMPLETE", "id": "tx9", "amount": "5.00", "destinationAddress": RECIP.upper().replace("0X", "0x"), "idempotencyKey": key}
    r = reconcile_ambiguous_gateway_outcome("blk::1", key, lambda k: resp, store)
    assert r == {"reconciled": True, "status": "CONFIRMED", "tx_hash": "tx9"}
    assert store.get_intent("blk::1")["status"] == "CONFIRMED"
