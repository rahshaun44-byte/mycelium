"""Correction boost (PARKED, see README): run only with athena_vector_db.correction_boost.patch applied.

A chunk is boosted only if sha256 of its exact text is in athena_correction_registry. Caller
metadata (kind=correction, a forged chunk_sha256) earns nothing; one changed byte loses the boost;
an unreachable registry means no boost (fail closed).
"""
import hashlib

import numpy as np
import pytest

import sentinel.intelligence.athena_vector_db as avdb
from src import athena_corrections as ac

QUESTION = "which kem protects telemetry"
FIX = "Owner correction: telemetry KEM is ML-KEM-768, configured; runtime unverified."


def _sha(t):
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def _fake_embedding(text: str):
    # The question and the stale document share one vector (dense rank 1); everything else is a
    # deterministic random vector, so the fix never starts at #1 and only the boost can lift it.
    if text == QUESTION or "(stale)" in text:
        text = "anchor"
    h = hashlib.sha256(text.encode()).digest()
    rng = np.random.default_rng(int.from_bytes(h[:8], "little"))
    v = rng.standard_normal(768)
    return list(v / np.linalg.norm(v))


@pytest.fixture
def make_store(tmp_path, monkeypatch):
    monkeypatch.setattr(avdb, "get_embedding", _fake_embedding)

    def make(registered, extra=()):
        avdb._EMBEDDING_CACHE.clear()
        s = avdb.AthenaVectorStore(db_path=tmp_path / f"vec{len(avdb._EMBEDDING_CACHE)}-{id(registered)}.db",
                                   registered_corrections=lambda: set(registered))
        for i in range(30):
            s.add_document(f"background note {i} about telemetry", source=f"doc{i}.md")
        for content, source, meta in extra:
            s.add_document(content, source=source, metadata=meta)
        return s
    return make


def _rank(results, source):
    return next((i for i, r in enumerate(results, 1) if r["source"] == source), None)


def test_registered_correction_outranks_its_unboosted_position(make_store):
    # A stale document that matches the question's words better, so the fix does not start at #1.
    stale = ("Which KEM protects telemetry? Telemetry KEM: Kyber (stale).", "old-notes.md", {})
    plain = make_store(set(), extra=[stale, (FIX, "qf-owner-correction", {})])
    boosted = make_store({_sha(FIX)}, extra=[stale, (FIX, "qf-owner-correction", {})])
    before = _rank(plain.similarity_search(QUESTION, top_k=40), "qf-owner-correction")
    after = _rank(boosted.similarity_search(QUESTION, top_k=40), "qf-owner-correction")
    assert before is not None and after is not None and after < before
    hit = next(r for r in boosted.similarity_search(QUESTION, top_k=40) if r["source"] == "qf-owner-correction")
    assert hit["registered_correction"] is True


def test_caller_declared_correction_gets_nothing(make_store):
    forged = {"kind": "correction", "chunk_sha256": _sha(FIX), "verified": True}
    plain = make_store(set(), extra=[(FIX + " ", "attacker", forged)])
    tagged = make_store({_sha(FIX)}, extra=[(FIX + " ", "attacker", forged)])
    a = plain.similarity_search(QUESTION, top_k=40)
    b = tagged.similarity_search(QUESTION, top_k=40)
    assert _rank(a, "attacker") == _rank(b, "attacker")
    assert all(not r.get("registered_correction") for r in b)


def test_one_changed_byte_loses_the_boost(make_store):
    s = make_store({_sha(FIX)}, extra=[(FIX.replace("768", "769"), "qf-owner-correction", {})])
    assert all(not r.get("registered_correction") for r in s.similarity_search(QUESTION, top_k=40))


def test_unreachable_registry_means_no_boost(make_store, tmp_path, monkeypatch):
    monkeypatch.setattr(avdb, "get_embedding", _fake_embedding)

    def broken():
        raise RuntimeError("db down")
    avdb._EMBEDDING_CACHE.clear()
    s = avdb.AthenaVectorStore(db_path=tmp_path / "broken.db", registered_corrections=broken)
    s.add_document(FIX, source="qf-owner-correction")
    [r] = s.similarity_search(QUESTION, top_k=5)
    assert not r.get("registered_correction")
