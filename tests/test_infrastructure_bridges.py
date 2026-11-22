"""Tests for QuantumFlex cross-node and subsystem bridge status endpoints."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from src import infrastructure_status as infra


def test_check_circle_status_reports_testnet_connected_when_sandbox_sealed(tmp_path, monkeypatch):
    qf_dir = tmp_path / ".config" / "qf"
    qf_dir.mkdir(parents=True)
    (qf_dir / "circle.env").write_text(
        "CIRCLE_API_KEY=TEST_API_KEY:id:secret\n"
        "CIRCLE_API_BASE=https://api.circle.com/v1/w3s\n"
        "CIRCLE_WALLET_ID=54c9430f-03a5-5a7a-9627-f51870959686\n"
        "CIRCLE_USDC_TOKEN_ID=ef87c8c3-85de-598a-af50-c5135eecfa74\n"
        "CIRCLE_CHAIN=ARC-TESTNET\n",
        encoding="utf-8",
    )
    sec = qf_dir / "circle_entity_secret.hex"
    sec.write_text("a" * 64 + "\n", encoding="utf-8")
    os.chmod(sec, 0o600)

    db = qf_dir / "circle_sandbox_intents.sqlite3"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE settlement_idempotency_keys (intent_key TEXT, status TEXT)")
    con.executemany(
        "INSERT INTO settlement_idempotency_keys VALUES (?, ?)",
        [("k1", "CONFIRMED"), ("k2", "CONFIRMED"), ("k3", "FAILED")],
    )
    con.commit()
    con.close()

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    st = infra.check_circle_status()
    assert st["status"] == "TESTNET_CONNECTED"
    assert st["environment"] == "SANDBOX_TESTNET"
    assert st["chain"] == "ARC-TESTNET"
    assert st["entity_secret_sealed_0600"] is True
    assert st["persisted_intents_total"] == 3
    assert st["persisted_intents_by_state"] == {"CONFIRMED": 2, "FAILED": 1}
    assert st["production_live_transfer_gate"] == "DENIED ($0.00 cap)"


def test_check_circle_status_fails_closed_if_secret_world_readable(tmp_path, monkeypatch):
    qf_dir = tmp_path / ".config" / "qf"
    qf_dir.mkdir(parents=True)
    (qf_dir / "circle.env").write_text(
        "CIRCLE_API_KEY=TEST_API_KEY:id:secret\n"
        "CIRCLE_WALLET_ID=54c9430f-03a5-5a7a-9627-f51870959686\n",
        encoding="utf-8",
    )
    sec = qf_dir / "circle_entity_secret.hex"
    sec.write_text("a" * 64 + "\n", encoding="utf-8")
    os.chmod(sec, 0o644)

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    st = infra.check_circle_status()
    assert st["entity_secret_sealed_0600"] is False
    assert st["status"] == "NOT_VERIFIED"


def test_check_foundry_status_includes_halmos_and_fstar():
    st = infra.check_foundry_status()
    assert st["status"] == "VERIFIED"
    assert st["total_test_suites"] == 9
    assert st["total_contract_tests"] == 111
    assert "3/3 PASS" in st["halmos_symbolic_verified"]
    assert "DISCHARGED" in st["fstar_z3_spec_verified"]
