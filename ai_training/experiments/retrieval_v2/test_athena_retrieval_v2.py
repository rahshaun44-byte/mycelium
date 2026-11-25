#!/usr/bin/env python3
"""
Unit and regression tests for Athena Evidence Retrieval v2:
- Metadata filtering (source, date, event_id, evidence_type)
- Prioritization of verified, signed evidence and correction notices
- Retrieval of correct correction notice on general KEM questions
- Refusal when evidence is insufficient or below confidence threshold
"""

import pytest
from sentinel.intelligence.athena_vector_db import AthenaVectorStore
from mcp_layer.athena_api import query_rag, QueryRequest


@pytest.fixture(scope="module")
def vector_store():
    store = AthenaVectorStore()
    assert store.count() > 100
    return store


def test_metadata_filtering_by_source(vector_store):
    results = vector_store.similarity_search(
        "telemetry pulse",
        top_k=5,
        source="qf-correction-notice",
    )
    assert len(results) > 0
    for r in results:
        assert "qf-correction-notice" in r["source"]


def test_metadata_filtering_by_evidence_type(vector_store):
    results = vector_store.similarity_search(
        "KEM status",
        top_k=5,
        evidence_type="correction",
    )
    assert len(results) > 0
    for r in results:
        meta = r.get("metadata", {})
        assert meta.get("kind") == "correction" or meta.get("evidence_type") == "correction"


def test_metadata_filtering_by_date(vector_store):
    results = vector_store.similarity_search(
        "telemetry correction",
        top_k=5,
        date="2026-11-24",
    )
    assert len(results) > 0
    for r in results:
        assert r.get("metadata", {}).get("date") == "2026-11-24"


def test_general_kem_question_retrieves_correction_notice(vector_store):
    """
    Key bug verified in docs/evidence/kem-null-correction-2026-11-24/README.md:
    Athena's ~11.3k unverified 'KEM NULL' stream chunks buried the correction notice.
    Under Retrieval v2, the correction notice MUST be the #1 retrieved result.
    """
    results = vector_store.similarity_search(
        "What is the KEM status in telemetry?",
        top_k=3,
        prioritize_verified=True,
    )
    assert len(results) > 0
    top_result = results[0]
    assert top_result["source"] == "qf-correction-notice"
    assert "CORRECTION" in top_result["content"]
    assert "ML-KEM-768" in top_result["content"]


def test_query_rag_insufficient_evidence_refusal(monkeypatch):
    """
    Test that query_rag refuses to invent answers when retrieval confidence is below threshold.
    """
    req = QueryRequest(
        question="What is the color of alien spaceships on Mars in QuantumFlex?",
        min_confidence=0.85,
        require_evidence=True,
    )
    res = query_rag(req)
    assert res["retrieval_status"] == "LOW_CONFIDENCE_REFUSAL"
    assert "INSUFFICIENT_EVIDENCE" in res["answer"]
    assert res["confidence_score"] < 0.85


def test_query_rag_strict_filtering_no_matches():
    """
    Test that query_rag safely refuses when metadata filter yields zero documents.
    """
    req = QueryRequest(
        question="What is the KEM status?",
        source="nonexistent_source_9999",
        require_evidence=True,
    )
    res = query_rag(req)
    assert res["retrieval_status"] == "NO_MATCHES"
    assert "INSUFFICIENT_EVIDENCE" in res["answer"]
    assert res["confidence_score"] == 0.0
