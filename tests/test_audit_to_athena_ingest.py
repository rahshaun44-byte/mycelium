#!/usr/bin/env python3
"""
tests/test_audit_to_athena_ingest.py
====================================
Regression and compliance test suite for the QuantumFlex Audit-to-Athena Ingest Bridge.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from scripts.ingest_audit_dossiers_to_athena import (
    chunk_dossier,
    chunk_report,
    compute_file_sha256,
    verify_ingest_compliance,
    IngestComplianceError,
    ingest_audit_artifacts,
)
from sentinel.intelligence.athena_vector_db import AthenaVectorStore

ROOT_DIR = Path(__file__).resolve().parents[1]
AUDITS_DIR = ROOT_DIR / "docs" / "evidence" / "audits"


def test_compliance_gate_fails_closed_when_policy_missing(monkeypatch, tmp_path):
    fake_policy = tmp_path / "NONEXISTENT_POLICY.md"
    monkeypatch.setattr("scripts.ingest_audit_dossiers_to_athena.POLICY_FILE", fake_policy)
    with pytest.raises(IngestComplianceError):
        verify_ingest_compliance()


def test_chunk_uniswap_v4_dossier():
    dossier_path = AUDITS_DIR / "UNISWAP_V4_AUDIT_DOSSIER.json"
    assert dossier_path.exists()
    chunks = chunk_dossier(dossier_path)

    assert len(chunks) >= 3
    types = [c["chunk_type"] for c in chunks]
    assert "executive_verdict" in types
    assert "verification_suite" in types
    assert "formal_invariants" in types

    for c in chunks:
        meta = c["metadata"]
        assert meta["audit_id"] == "QF-AUDIT-005"
        assert meta["category"] == "security_audit"
        assert meta["evidence_tier"] == "verified"
        assert meta["access_role"] == "sovereign_internal"
        assert len(meta["doc_sha256"]) == 64


def test_chunk_aave_v3_dossier_findings():
    dossier_path = AUDITS_DIR / "AAVE_V3_AUDIT_DOSSIER.json"
    assert dossier_path.exists()
    chunks = chunk_dossier(dossier_path)

    finding_chunks = [c for c in chunks if c["chunk_type"] == "audit_finding"]
    assert len(finding_chunks) == 3
    finding_ids = [c["metadata"]["finding_id"] for c in finding_chunks]
    assert "QF-AAVE3-FINDING-001" in finding_ids
    assert "QF-AAVE3-FINDING-002" in finding_ids
    assert "QF-AAVE3-FINDING-003" in finding_ids


def test_chunk_usdt0_dossier_security_invariants():
    dossier_path = AUDITS_DIR / "USDT0_AUDIT_DOSSIER.json"
    assert dossier_path.exists()
    chunks = chunk_dossier(dossier_path)

    inv_chunks = [c for c in chunks if c["chunk_type"] == "formal_invariants"]
    assert len(inv_chunks) == 1
    content = inv_chunks[0]["content"]
    assert "solvency_invariant" in content
    assert "Locked USDT on Ethereum Mainnet" in content


def test_chunk_report_markdown_sections():
    report_path = AUDITS_DIR / "UNISWAP_V4_AUDIT_REPORT.md"
    assert report_path.exists()
    chunks = chunk_report(report_path)

    assert len(chunks) >= 3
    assert any("Executive Summary" in c["title"] for c in chunks)
    assert any("Security Surfaces Audited" in c["title"] for c in chunks)


def test_privacy_scrubbing_redacts_sensitive_patterns(tmp_path):
    synthetic_dossier = {
        "audit_id": "QF-TEST-001",
        "target": "Synthetic Protocol",
        "research_verdict": {
            "summary": "Verified locally by user at /home/testuser/secret on IP 192.168.1.50 with token sk_live_1234567890abcdef1234"
        }
    }
    test_file = tmp_path / "TEST_AUDIT_DOSSIER.json"
    test_file.write_text(json.dumps(synthetic_dossier), encoding="utf-8")

    chunks = chunk_dossier(test_file)
    content = chunks[0]["content"]
    assert "192.168.1.50" not in content
    assert "[REDACTED_LAN_IP]" in content
    assert "sk_live_" not in content
    assert "[REDACTED_SECRET]" in content
    assert "/home/testuser/" not in content
    assert "/home/[REDACTED_USER]/" in content


def test_idempotent_ingest_into_temp_vector_store(tmp_path, monkeypatch):
    test_db = tmp_path / "test_athena.db"
    store = AthenaVectorStore(db_path=test_db)

    # Ingest QF-AUDIT-005 into temporary store
    res1 = ingest_audit_artifacts(store, audit_id_filter="QF-AUDIT-005", dry_run=False)
    count1 = store.count()
    assert count1 > 0
    assert res1["total_chunks"] == count1

    # Ingest QF-AUDIT-005 a second time; count must not double (idempotent replacement)
    res2 = ingest_audit_artifacts(store, audit_id_filter="QF-AUDIT-005", dry_run=False)
    count2 = store.count()
    assert count2 == count1, f"Expected idempotent count {count1}, got {count2}"
