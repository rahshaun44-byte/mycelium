#!/usr/bin/env python3
"""
Unit and Attack Simulation Tests for Independent Audit Ledger Verifier (S6.3.1)

Tests:
1. Valid audit chain verification
2. Record modification detection (content tamper)
3. Record deletion detection (gap in sequence)
4. Sequence number duplication / tampering
5. Whole-chain rewrite attack detection via external anchor check

Author: Rahshaun Chambers
Repository: https://github.com/rahshaun44-byte/mycelium
"""

import unittest
import sqlite3
import tempfile
import os
import sys
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from verify_sentinel_audit import (
    verify_audit_database,
    compute_record_hash,
    GENESIS_HASH
)

class TestIndependentAuditVerifier(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.test_dir, "test_audit.db")
        self._create_mock_database(num_records=100)

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def _create_mock_database(self, num_records: int) -> str:
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute("""
            CREATE TABLE audit_log (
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

    def test_01_valid_chain(self):
        res = verify_audit_database(self.db_path)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.total_records, 100)
        self.assertFalse(res.detected_tamper)
        self.assertEqual(len(res.mismatches), 0)

    def test_02_detect_content_modification(self):
        # Tamper: alter decision in record 50 to invalid/different value
        con = sqlite3.connect(self.db_path)
        con.execute("UPDATE audit_log SET decision = 99 WHERE sequence = 50")
        con.commit()
        con.close()

        res = verify_audit_database(self.db_path)
        self.assertFalse(res.is_valid)
        self.assertTrue(res.detected_tamper)
        self.assertTrue(any("Content tampered at seq 50" in m for m in res.mismatches))

    def test_03_detect_record_deletion(self):
        # Tamper: delete record 40
        con = sqlite3.connect(self.db_path)
        con.execute("DELETE FROM audit_log WHERE sequence = 40")
        con.commit()
        con.close()

        res = verify_audit_database(self.db_path)
        self.assertFalse(res.is_valid)
        self.assertTrue(res.detected_tamper)
        self.assertTrue(any("Sequence discontinuity: expected 40, found 41" in m for m in res.mismatches))

    def test_04_detect_sequence_gap(self):
        # Tamper: shift sequence numbers
        con = sqlite3.connect(self.db_path)
        con.execute("UPDATE audit_log SET sequence = 999 WHERE sequence = 80")
        con.commit()
        con.close()

        res = verify_audit_database(self.db_path)
        self.assertFalse(res.is_valid)
        self.assertTrue(res.detected_tamper)

    def test_05_detect_whole_chain_rewrite_via_external_anchor(self):
        # Obtain original valid head
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute("SELECT current_hash FROM audit_log ORDER BY sequence DESC LIMIT 1")
        original_head = cur.fetchone()[0]
        con.close()

        # Attacker rewrites record 10, then re-hashes every record 11..100 forward!
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute("SELECT sequence, timestamp, event_type, decision FROM audit_log ORDER BY sequence ASC")
        rows = cur.fetchall()

        # Attacker rewrites record 10 to unauthorized ALLOW / different decision
        tampered_rows = []
        for seq, ts, ev, dec in rows:
            if seq == 10:
                dec = 99  # Attacker alters decision
            tampered_rows.append((seq, ts, ev, dec))

        # Attacker recomputes entire hash chain
        con.execute("DELETE FROM audit_log")
        prev = GENESIS_HASH
        for seq, ts, ev, dec in tampered_rows:
            c_hash = compute_record_hash(prev, seq, ts, ev, dec)
            con.execute("INSERT INTO audit_log VALUES (?, ?, ?, ?, ?, ?)", (seq, ts, ev, dec, prev, c_hash))
            prev = c_hash
        con.commit()
        con.close()

        # Without external anchor, the internal chain appears internally consistent:
        internal_res = verify_audit_database(self.db_path)
        self.assertTrue(internal_res.is_valid, "Internal hash chain is mathematically consistent after full rewrite")

        # BUT with external anchor, the rewrite is IMMEDIATELY DETECTED and REJECTED:
        anchored_res = verify_audit_database(self.db_path, expected_head=original_head)
        self.assertFalse(anchored_res.is_valid)
        self.assertTrue(anchored_res.detected_tamper)
        self.assertFalse(anchored_res.external_head_matched)
        self.assertTrue(any("External Head Mismatch" in m for m in anchored_res.mismatches))

    def test_06_detect_external_witness_rollback(self):
        from unittest.mock import patch
        # Ledger has 100 records. Witness has seen up to sequence 150.
        mock_witness_data = {
            "status": "OK",
            "node_id": "pixel-11-pro",
            "latest_sequence": 150,
            "latest_head_hash": "deadbeef" * 8
        }
        with patch("verify_sentinel_audit.query_witness_checkpoint", return_value=mock_witness_data):
            res = verify_audit_database(self.db_path, witness_url="http://mock-witness:8080")
            self.assertFalse(res.is_valid)
            self.assertTrue(res.detected_tamper)
            self.assertTrue(res.rollback_detected)
            self.assertTrue(any("UNKNOWN — EXTERNAL CHECKPOINT ROLLBACK DETECTED" in m for m in res.mismatches))

    def test_07_detect_external_witness_fork(self):
        from unittest.mock import patch
        # Ledger has 100 records. Witness has seen seq 100, but with a different head hash (a fork).
        mock_witness_data = {
            "status": "OK",
            "node_id": "pixel-11-pro",
            "latest_sequence": 100,
            "latest_head_hash": "deadbeef" * 8
        }
        with patch("verify_sentinel_audit.query_witness_checkpoint", return_value=mock_witness_data):
            res = verify_audit_database(self.db_path, witness_url="http://mock-witness:8080")
            self.assertFalse(res.is_valid)
            self.assertTrue(res.detected_tamper)
            self.assertTrue(res.fork_detected)
            self.assertTrue(any("UNKNOWN — EXTERNAL CHECKPOINT FORK DETECTED" in m for m in res.mismatches))

    def test_08_witness_synchronized_and_valid(self):
        from unittest.mock import patch
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute("SELECT current_hash FROM audit_log WHERE sequence = 100")
        actual_head = cur.fetchone()[0]
        con.close()

        mock_witness_data = {
            "status": "OK",
            "node_id": "pixel-11-pro",
            "latest_sequence": 100,
            "latest_head_hash": actual_head
        }
        with patch("verify_sentinel_audit.query_witness_checkpoint", return_value=mock_witness_data):
            res = verify_audit_database(self.db_path, witness_url="http://mock-witness:8080")
            self.assertTrue(res.is_valid)
            self.assertFalse(res.detected_tamper)
            self.assertFalse(res.rollback_detected)
            self.assertFalse(res.fork_detected)

if __name__ == "__main__":
    unittest.main()
