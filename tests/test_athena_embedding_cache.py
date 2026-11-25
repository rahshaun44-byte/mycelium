"""Athena embedding cache: appends grow incrementally, deletions force a full reload.

Background: every Kafka pulse ingested into Athena changed the cache version, so each phone
question re-parsed the whole store (22-26 s measured in athena-node on 2026-11-25).
"""
import hashlib

import numpy as np
import pytest

import sentinel.intelligence.athena_vector_db as avdb


def _fake_embedding(text: str):
    # Deterministic 768-d vector per text; similar texts are not needed for these tests.
    h = hashlib.sha256(text.encode()).digest()
    rng = np.random.default_rng(int.from_bytes(h[:8], "little"))
    v = rng.standard_normal(768).astype(float)
    return list(v / np.linalg.norm(v))


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(avdb, "get_embedding", _fake_embedding)
    avdb._EMBEDDING_CACHE.clear()
    avdb._CACHE_STATS.update(full=0, incremental=0)
    s = avdb.AthenaVectorStore(db_path=tmp_path / "vec.db")
    for i in range(5):
        assert s.add_document(f"base document {i}", source=f"doc{i}.md")
    return s


def _ids(cache):
    return [r[0] for r in cache["records"]]


def test_append_extends_cache_without_full_reload(store):
    first = store._get_cache()
    assert avdb._CACHE_STATS == {"full": 1, "incremental": 0}
    assert store.add_document("pulse 1 telemetry", source="qf-telemetry-stream")
    assert store.add_document("pulse 2 telemetry", source="qf-telemetry-stream")
    second = store._get_cache()
    assert avdb._CACHE_STATS == {"full": 1, "incremental": 1}
    assert _ids(second) == _ids(first) + [6, 7]
    assert second["matrix"].shape == (7, 768)
    # The incremental cache equals what a cold full load would build.
    avdb._EMBEDDING_CACHE.clear()
    cold = store._get_cache()
    assert _ids(cold) == _ids(second)
    np.testing.assert_array_equal(cold["matrix"], second["matrix"])


def test_new_document_is_searchable_after_incremental_refresh(store):
    store._get_cache()
    store.add_document("the unique reassembly answer is 64", source="qfxk.md")
    hits = store.similarity_search("the unique reassembly answer is 64", top_k=1)
    assert hits[0]["source"] == "qfxk.md"
    assert avdb._CACHE_STATS["incremental"] == 1


def test_unchanged_store_uses_cache(store):
    store._get_cache()
    store._get_cache()
    assert avdb._CACHE_STATS == {"full": 1, "incremental": 0}


def test_delete_forces_full_reload_and_drops_rows(store):
    store._get_cache()
    assert store.delete_by_source("doc2.md") == 1
    after = store._get_cache()
    assert avdb._CACHE_STATS["full"] == 2
    assert all(r[1] != "doc2.md" for r in after["records"])
    assert after["matrix"].shape == (4, 768)


def test_delete_then_add_with_same_count_is_not_mistaken_for_append(store, tmp_path):
    """A delete followed by an add can keep COUNT equal; the cache must not serve stale rows."""
    store._get_cache()
    # Delete through another connection (no invalidate hook), as another process would.
    import sqlite3
    conn = sqlite3.connect(store.db_path)
    with conn:
        conn.execute("DELETE FROM neural_chunks WHERE source = 'doc0.md'")
    conn.close()
    store.add_document("replacement", source="new.md")
    after = store._get_cache()
    sources = [r[1] for r in after["records"]]
    assert "doc0.md" not in sources and "new.md" in sources
    assert avdb._CACHE_STATS["full"] == 2


def test_concurrent_cold_loads_build_once(store, monkeypatch):
    """Warm-up thread and a first question arriving together must not both parse the store."""
    import threading
    import time as _time

    avdb._EMBEDDING_CACHE.clear()
    avdb._CACHE_STATS.update(full=0, incremental=0)
    real = avdb.AthenaVectorStore._parse_rows

    def slow_parse(rows):
        _time.sleep(0.2)  # widen the race window
        return real(rows)

    monkeypatch.setattr(avdb.AthenaVectorStore, "_parse_rows", staticmethod(slow_parse))
    threads = [threading.Thread(target=store._get_cache) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert avdb._CACHE_STATS["full"] == 1
