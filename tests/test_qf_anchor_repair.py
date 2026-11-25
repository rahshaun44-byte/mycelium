"""Anchor repair: verifies before submitting, never invents a root, reports every outcome."""
import importlib.util
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from src.telemetry_signing import sign_pulse

spec = importlib.util.spec_from_file_location("ar", Path(__file__).resolve().parents[1] / "scripts/qf_anchor_repair.py")
ar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ar)


class Bridge:
    def __init__(self, answers): self.answers, self.sent = answers, []
    def submit(self, env): self.sent.append(env["event_id"]); return self.answers[env["event_id"]]


def test_gap_query_and_parsing():
    seen = {}
    def psql(sql):
        seen["sql"] = sql
        return json.dumps({"v": 1, "key_id": "k", "event_id": "e1", "signed": "s", "sig": "a" * 128}) + "\n"
    gaps = ar.find_gaps(10, psql=psql)
    assert gaps[0]["event_id"] == "e1"
    assert "not exists (select 1 from ledger_anchors" in seen["sql"] and "'10 minutes'" in seen["sql"]
    assert "e.source = 'consumer'" in seen["sql"]  # pre-bridge backfill is history, not a gap


def test_valid_envelopes_resubmitted_and_tampered_one_refused():
    key = Ed25519PrivateKey.generate()
    pins = {"kid": key.public_key()}
    good = sign_pulse({"event_id": "e-good", "data": {"ram_used_pct": 30}}, key, "kid")
    dup = sign_pulse({"event_id": "e-dup", "data": {"ram_used_pct": 31}}, key, "kid")
    bad = dict(sign_pulse({"event_id": "e-bad", "data": {"ram_used_pct": 32}}, key, "kid"))
    bad["signed"] = bad["signed"].replace("32", "99")
    bridge = Bridge({"e-good": "anchored", "e-dup": "duplicate"})
    res = ar.repair([good, dup, bad], bridge, pins)
    assert res == {"e-good": "anchored", "e-dup": "duplicate", "e-bad": "bad_envelope"}
    assert bridge.sent == ["e-good", "e-dup"]  # the tampered envelope never reached the engine
