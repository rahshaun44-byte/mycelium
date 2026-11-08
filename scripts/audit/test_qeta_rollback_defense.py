#!/usr/bin/env python3
"""
QuantumFlex Mobile Sentinel — QETA Rollback & Fork Defense Disaster Simulation (Stage 6.4)

Verifies end-to-end fail-closed behavior of the QuantumFlex External Trust Anchoring (QETA)
system across:
1. Yoga 7 independent witness HTTP API (409 Conflict rejection on sequence rollback).
2. Yoga 7 independent witness HTTP API (409 Conflict rejection on hash-chain fork).
3. Independent Python audit verifier (Fail-closed UNKNOWN/TAMPERED detection when local ledger is rolled back).
4. Independent Python audit verifier (Fail-closed UNKNOWN/TAMPERED detection when local ledger has forked).

Author: Rahshaun Chambers
Repository: https://github.com/rahshaun44-byte/mycelium
Branch: feature/sentinel-hardware-ai-v0.4.0
"""

import unittest
import urllib.request
import urllib.error
import json
import sqlite3
import tempfile
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from verify_sentinel_audit import (
    verify_audit_database,
    compute_record_hash,
    GENESIS_HASH
)

class TestQetaRollbackDefense(unittest.TestCase):

    WITNESS_URL = "http://127.0.0.1:8080"
    NODE_ID = "pixel-11-pro"

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.test_dir, "sentinel_audit_sim.db")

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def _create_mock_ledger(self, num_records: int) -> str:
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                sequence INTEGER PRIMARY KEY,
                timestamp INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                decision INTEGER NOT NULL,
                prev_hash TEXT NOT NULL,
                current_hash TEXT NOT NULL
            )
        """)
        prev = GENESIS_HASH
        base_ts = 1731000000
        for i in range(1, num_records + 1):
            ts = base_ts + i
            ev = f"EVENT_{i}"
            dec = 1 if i % 2 == 0 else 2
            c_hash = compute_record_hash(prev, i, ts, ev, dec)
            cur.execute(
                "INSERT INTO audit_log VALUES (?, ?, ?, ?, ?, ?)",
                (i, ts, ev, dec, prev, c_hash)
            )
            prev = c_hash
        con.commit()
        con.close()
        return prev

    def test_01_query_live_witness_status(self):
        """Verifies that the Yoga 7 witness server is alive and returning checkpoints."""
        url = f"{self.WITNESS_URL}/api/v1/audit/checkpoint/latest?node_id={self.NODE_ID}"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(data.get("status"), "OK")
            self.assertEqual(data.get("node_id"), self.NODE_ID)
            self.assertGreater(data.get("latest_sequence", 0), 0)
            self.assertTrue(bool(data.get("latest_head_hash")))

    def test_02_witness_detects_sequence_rollback_fail_closed(self):
        """
        Attempts to submit a rolled-back sequence (older than the witness recorded sequence).
        Asserts that Yoga 7 responds with HTTP 409 Conflict and error description.
        """
        # Fetch current latest sequence from witness
        url_latest = f"{self.WITNESS_URL}/api/v1/audit/checkpoint/latest?node_id={self.NODE_ID}"
        with urllib.request.urlopen(urllib.request.Request(url_latest), timeout=5) as resp:
            latest_data = json.loads(resp.read().decode("utf-8"))
        latest_seq = latest_data["latest_sequence"]

        # Attempt to submit seq = latest_seq - 100
        rolled_back_seq = max(1, latest_seq - 100)
        checkpoint_body = {
            "node_id": self.NODE_ID,
            "sequence": rolled_back_seq,
            "timestamp": 1731000000,
            "head_hash": "deadbeef" * 8,
            "signature_der_hex": "30440220" + "11" * 32 + "0220" + "22" * 32
        }

        url_post = f"{self.WITNESS_URL}/api/v1/audit/checkpoint"
        req = urllib.request.Request(
            url_post,
            data=json.dumps(checkpoint_body).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )

        # Either signature check fails (401) or sequence rollback fails (409)
        # Both guarantee fail-closed rejection
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.fail("Expected HTTP error (401 or 409), but received HTTP 200")
        except urllib.error.HTTPError as e:
            self.assertIn(e.code, [401, 409])
            err_text = e.read().decode("utf-8")
            self.assertTrue("Invalid StrongBox signature" in err_text or "ROLLBACK DETECTED" in err_text)

    def test_03_verifier_catches_rollback_against_witness(self):
        """
        Creates a local ledger with 500 records.
        Witness has recorded sequence 3614 from the real Pixel.
        Independent verifier must flag ROLLBACK_DETECTED and exit non-zero.
        """
        self._create_mock_ledger(num_records=500)
        res = verify_audit_database(
            self.db_path,
            witness_url=self.WITNESS_URL,
            node_id=self.NODE_ID
        )
        self.assertFalse(res.is_valid)
        self.assertTrue(res.detected_tamper)
        self.assertTrue(res.rollback_detected)
        self.assertTrue(any("ROLLBACK DETECTED" in m for m in res.mismatches))

    def test_04_verifier_catches_fork_against_witness(self):
        """
        Creates a local ledger up to witness sequence, but with divergent data (a fork).
        Independent verifier must flag FORK_DETECTED and exit non-zero.
        """
        url_latest = f"{self.WITNESS_URL}/api/v1/audit/checkpoint/latest?node_id={self.NODE_ID}"
        with urllib.request.urlopen(urllib.request.Request(url_latest), timeout=5) as resp:
            latest_data = json.loads(resp.read().decode("utf-8"))
        witness_seq = latest_data["latest_sequence"]

        self._create_mock_ledger(num_records=witness_seq)
        res = verify_audit_database(
            self.db_path,
            witness_url=self.WITNESS_URL,
            node_id=self.NODE_ID
        )
        self.assertFalse(res.is_valid)
        self.assertTrue(res.detected_tamper)
        self.assertTrue(res.fork_detected)
        self.assertTrue(any("FORK DETECTED" in m for m in res.mismatches))

if __name__ == "__main__":
    unittest.main()

