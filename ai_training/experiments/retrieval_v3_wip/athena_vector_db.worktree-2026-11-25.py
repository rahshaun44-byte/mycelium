#!/usr/bin/env python3
"""
═════════════════════════════════════════════════════════════════════
  QUANTUM FLEX: ATHENA NATIVE VECTOR STORE & COGNITIVE MEMORY
═════════════════════════════════════════════════════════════════════
Lightweight, zero-DLL dependency, pure-Python SQLite vector store.
Uses Ollama `nomic-embed-text` for 768-dim embeddings and fast
cosine-similarity search over knowledge artifacts.
"""

import os
import sys
import json
import math
import hashlib
import sqlite3
import threading
import urllib.request
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Tuple, Optional

# Thread-safe in-memory cache for neural_chunks embeddings & records
_CACHE_LOCK = threading.Lock()
_EMBEDDING_CACHE: Dict[str, Dict[str, Any]] = {}

# Safe console rendering for Windows
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT_DIR = Path(__file__).resolve().parents[2]
DB_PATH = ROOT_DIR / "sentinel" / "intelligence" / "athena_vectors.db"
OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "nomic-embed-text")

def get_embedding(text: str) -> List[float]:
    """Generates 768-dim embedding via local Ollama nomic-embed-text."""
    url = f"{OLLAMA_URL}/api/embeddings"
    data = json.dumps({"model": EMBED_MODEL, "prompt": text}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            return res.get("embedding", [])
    except Exception as e:
        print(f"[-] Embedding generation error: {e}")
        return []

def cosine_similarity(v1: List[float], v2: List[float]) -> float:
    """Computes cosine similarity between two float vectors."""
    if not v1 or not v2 or len(v1) != len(v2):
        return 0.0
    dot = sum(a * b for a, b in zip(v1, v2))
    norm_a = math.sqrt(sum(a * a for a, b in zip(v1, v2)))
    norm_b = math.sqrt(sum(b * b for a, b in zip(v1, v2)))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)

class AthenaVectorStore:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self.apply_migrations()

    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS neural_chunks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        source TEXT,
                        content TEXT,
                        metadata JSON,
                        embedding JSON,
                        created_at TEXT
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_source ON neural_chunks(source);")
                conn.execute("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS neural_chunks_fts USING fts5(
                        content,
                        source,
                        tokenize='unicode61'
                    );
                """)
                # Self-healing synchronization of FTS table
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM neural_chunks_fts")
                fts_c = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM neural_chunks")
                nc_c = cur.fetchone()[0]
                if fts_c != nc_c:
                    conn.execute("DELETE FROM neural_chunks_fts")
                    conn.execute("INSERT INTO neural_chunks_fts (rowid, content, source) SELECT id, content, source FROM neural_chunks")
        finally:
            conn.close()

    def apply_migrations(self):
        """Applies SQL schema migrations non-destructively."""
        migrations_dir = Path(__file__).resolve().parent / "migrations"
        if not migrations_dir.exists():
            return
        sql_files = sorted(migrations_dir.glob("*.sql"))
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                for sql_file in sql_files:
                    sql_text = sql_file.read_text(encoding="utf-8")
                    conn.executescript(sql_text)
        finally:
            conn.close()

    def get_or_create_document(self, source: str, content: str = "", metadata: dict = None) -> int:
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                cur = conn.cursor()
                cur.execute("SELECT id FROM documents WHERE source = ?", (source,))
                row = cur.fetchone()
                if row:
                    return row[0]
                meta_json = json.dumps(metadata or {}, sort_keys=True)
                cur.execute(
                    "INSERT INTO documents (source, content, metadata, created_at) VALUES (?, ?, ?, ?)",
                    (source, content, meta_json, datetime.now().isoformat())
                )
                return cur.lastrowid
        finally:
            conn.close()

    def add_claim(
        self,
        claim_id: str,
        document_id: int,
        claim_text: str,
        byte_offset_start: int,
        byte_offset_end: int,
        source_sha256: str,
        claim_sha256: str,
        epistemic_tier: str,
    ) -> bool:
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO claims (
                        claim_id, document_id, claim_text, byte_offset_start,
                        byte_offset_end, source_sha256, claim_sha256, epistemic_tier, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        claim_id, document_id, claim_text, byte_offset_start,
                        byte_offset_end, source_sha256, claim_sha256, epistemic_tier,
                        datetime.now().isoformat()
                    )
                )
            return True
        finally:
            conn.close()

    def get_claim(self, claim_id: str) -> Optional[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM claims WHERE claim_id = ?", (claim_id,))
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_claims_by_source(self, source_sha256: str) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM claims WHERE source_sha256 = ?", (source_sha256,))
            return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def add_evidence_span(
        self,
        span_id: str,
        claim_id: str,
        doc_uri: str,
        source_type: str,
        merkle_root: str,
        leaf_index: int,
        leaf_hash: str,
        inclusion_proof: List[Dict[str, Any]],
    ) -> bool:
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO evidence_spans (
                        span_id, claim_id, doc_uri, source_type,
                        merkle_root, leaf_index, leaf_hash, inclusion_proof_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        span_id, claim_id, doc_uri, source_type,
                        merkle_root, leaf_index, leaf_hash,
                        json.dumps(inclusion_proof)
                    )
                )
            return True
        finally:
            conn.close()

    def get_evidence_spans(self, claim_id: str) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM evidence_spans WHERE claim_id = ?", (claim_id,))
            rows = cur.fetchall()
            results = []
            for r in rows:
                d = dict(r)
                d["inclusion_proof"] = json.loads(d.pop("inclusion_proof_json"))
                results.append(d)
            return results
        finally:
            conn.close()

    def add_verification_record(
        self,
        record_id: str,
        claim_id: str,
        verifier_kernel: str,
        kernel_version: str,
        status: str,
        assumptions: List[str],
        proof_script: str,
        execution_time_ms: float,
    ) -> bool:
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO verification_records (
                        record_id, claim_id, verifier_kernel, kernel_version,
                        status, assumptions_json, proof_script, execution_time_ms, verified_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record_id, claim_id, verifier_kernel, kernel_version,
                        status, json.dumps(assumptions), proof_script,
                        execution_time_ms, datetime.now().isoformat()
                    )
                )
            return True
        finally:
            conn.close()

    def get_verification_records(self, claim_id: str) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM verification_records WHERE claim_id = ?", (claim_id,))
            rows = cur.fetchall()
            results = []
            for r in rows:
                d = dict(r)
                d["assumptions"] = json.loads(d.pop("assumptions_json"))
                results.append(d)
            return results
        finally:
            conn.close()

    def add_decontamination_record(
        self,
        paper_id: str,
        source_uri: str,
        content_sha256: str,
        minhash_signature: str,
        benchmark_leakage_score: float,
        quarantine_status: str,
    ) -> bool:
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO decontamination_records (
                        paper_id, source_uri, content_sha256, minhash_signature,
                        benchmark_leakage_score, quarantine_status, audited_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        paper_id, source_uri, content_sha256, minhash_signature,
                        benchmark_leakage_score, quarantine_status, datetime.now().isoformat()
                    )
                )
            return True
        finally:
            conn.close()

    def get_decontamination_record(self, paper_id_or_sha256: str) -> Optional[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT * FROM decontamination_records WHERE paper_id = ? OR content_sha256 = ?",
                (paper_id_or_sha256, paper_id_or_sha256)
            )
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def invalidate_cache(self):
        """Invalidates the in-memory embedding cache for this database."""
        canonical = str(Path(self.db_path).resolve())
        with _CACHE_LOCK:
            _EMBEDDING_CACHE.pop(canonical, None)

    def delete_by_source(self, source: str) -> int:
        """Removes existing chunks for a given source document to guarantee idempotent re-ingestion."""
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute("DELETE FROM neural_chunks_fts WHERE rowid IN (SELECT id FROM neural_chunks WHERE source = ?)", (source,))
                cur = conn.execute("DELETE FROM neural_chunks WHERE source = ?", (source,))
                self.invalidate_cache()
                return cur.rowcount
        finally:
            conn.close()

    def add_document(self, content: str, source: str = "manual", metadata: dict = None):
        if not metadata:
            metadata = {}
        else:
            metadata = dict(metadata)
        metadata.setdefault("chunk_sha256", hashlib.sha256(content.encode("utf-8")).hexdigest())
        metadata.setdefault("access_role", "sovereign_internal")
        embedding = get_embedding(content)
        if not embedding:
            return False
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO neural_chunks (source, content, metadata, embedding, created_at) VALUES (?, ?, ?, ?, ?)",
                    (source, content, json.dumps(metadata, sort_keys=True), json.dumps(embedding), datetime.now().isoformat())
                )
                chunk_id = cur.lastrowid
                conn.execute(
                    "INSERT INTO neural_chunks_fts (rowid, content, source) VALUES (?, ?, ?)",
                    (chunk_id, content, source)
                )
            self.invalidate_cache()
            return True
        finally:
            conn.close()

    def get_source_sha256(self, source: str) -> Optional[str]:
        """Retrieves the doc_sha256 for a given source document if present in metadata."""
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.cursor()
            cur.execute("SELECT metadata FROM neural_chunks WHERE source = ? LIMIT 1", (source,))
            row = cur.fetchone()
            if row and row[0]:
                try:
                    meta = json.loads(row[0])
                    return meta.get("doc_sha256")
                except Exception:
                    return None
            return None
        finally:
            conn.close()

    def get_all_sources(self) -> List[str]:
        """Returns all distinct source document names currently indexed."""
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.cursor()
            cur.execute("SELECT DISTINCT source FROM neural_chunks")
            return [r[0] for r in cur.fetchall()]
        finally:
            conn.close()

    def _get_cache(self) -> Dict[str, Any]:
        """Returns in-memory cache of neural_chunks embeddings & records.
        Automatically checks version (COUNT, MAX(id), SUM(id)) and reloads if stale."""
        canonical = str(Path(self.db_path).resolve())
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(SUM(id), 0) FROM neural_chunks")
            current_version = cur.fetchone()
        finally:
            conn.close()

        with _CACHE_LOCK:
            cached = _EMBEDDING_CACHE.get(canonical)
            if cached is not None and cached.get("version") == current_version:
                return cached

        # Reload cache from SQLite
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.cursor()
            cur.execute("SELECT id, source, content, metadata, embedding FROM neural_chunks")
            rows = cur.fetchall()
        finally:
            conn.close()

        records = []
        embs = []
        for r_id, source, content, meta_raw, emb_raw in rows:
            try:
                meta = json.loads(meta_raw) if meta_raw else {}
                doc_role = meta.get("access_role", "sovereign_internal")
                emb = json.loads(emb_raw)
                records.append((r_id, source, content, meta, doc_role))
                embs.append(emb)
            except Exception:
                continue

        try:
            import numpy as np
            matrix = np.array(embs, dtype=np.float32) if embs else np.zeros((0, 768), dtype=np.float32)
        except ImportError:
            matrix = None

        new_cached = {
            "version": current_version,
            "records": records,
            "matrix": matrix,
            "raw_embs": embs,
        }
        with _CACHE_LOCK:
            _EMBEDDING_CACHE[canonical] = new_cached
        return new_cached

    def similarity_search(
        self,
        query: str,
        top_k: int = 4,
        allowed_roles: List[str] = None,
        source: Optional[str] = None,
        date: Optional[str] = None,
        event_id: Optional[str] = None,
        evidence_type: Optional[str] = None,
        metadata_filters: Optional[Dict[str, Any]] = None,
        prioritize_verified: bool = True,
    ) -> List[Dict[str, Any]]:
        import re

        query_emb = get_embedding(query)
        if not query_emb:
            return []

        cached = self._get_cache()
        records = cached.get("records", [])
        if not records:
            return []

        tokens = re.findall(r"[\w\d]+", query)
        stopwords = {
            "what", "is", "the", "in", "of", "and", "or", "to", "a", "an",
            "for", "on", "with", "as", "by", "at", "from", "that", "this",
            "it", "are", "was", "were", "be", "been", "being", "have", "has",
            "had", "do", "does", "did", "can", "could", "should", "would",
            "how", "why", "when", "where", "who", "which", "some", "many",
            "most", "more", "into", "across", "about", "under", "between",
        }
        content_tokens = [t for t in tokens if t.lower() not in stopwords and len(t) > 1]
        target_tokens = (content_tokens if content_tokens else [t for t in tokens if len(t) > 2])[:10]
        lower_content_tokens = {t.lower() for t in target_tokens if len(t) >= 3}

        # Lexical search via SQLite FTS5
        lexical_ranks = {}
        if target_tokens:
            fts_query = " OR ".join([f'"{t}"' for t in target_tokens])
            conn = sqlite3.connect(self.db_path)
            try:
                cur = conn.cursor()
                cur.execute(
                    "SELECT rowid, bm25(neural_chunks_fts) FROM neural_chunks_fts WHERE neural_chunks_fts MATCH ? ORDER BY bm25(neural_chunks_fts) LIMIT 120",
                    (fts_query,),
                )
                for l_rank, (rowid, _bm) in enumerate(cur.fetchall(), start=1):
                    lexical_ranks[rowid] = l_rank
            except Exception:
                pass
            finally:
                conn.close()

        effective_filters = dict(metadata_filters or {})
        if date:
            effective_filters["date"] = date
        if event_id:
            effective_filters["event_id"] = event_id
        if evidence_type:
            effective_filters["evidence_type"] = evidence_type

        has_filters = bool(source or effective_filters)

        def passes_filters(r_source: str, meta: Dict[str, Any]) -> bool:
            if source and source.lower() not in r_source.lower():
                return False
            for k, expected_v in effective_filters.items():
                if k in ("kind", "evidence_type"):
                    actual_v = meta.get("kind") or meta.get("evidence_type") or meta.get("type")
                    if str(expected_v).lower() != str(actual_v).lower():
                        return False
                else:
                    if str(meta.get(k, "")).lower() != str(expected_v).lower():
                        return False
            return True

        def compute_evidence_boost(r_source: str, meta: Dict[str, Any]) -> float:
            if not prioritize_verified:
                return 1.0
            boost = 1.0
            if meta.get("kind") == "correction" or "qf-correction-notice" in r_source:
                boost *= 2.25
            if meta.get("signed") or meta.get("signature") or meta.get("runtime_kem_verified") is True:
                boost *= 1.45
            elif meta.get("status") == "VERIFIED" or meta.get("epistemic_tier") in ("T1_VERIFIED", "EMPIRICAL"):
                boost *= 1.35
            if r_source == "qf-telemetry-stream":
                boost *= 0.45
            elif "TRUTH_LOG_MASTER.md" in r_source:
                boost *= 0.86
            if lower_content_tokens:
                src_tokens = {t.lower() for t in re.findall(r"[A-Za-z0-9]+", r_source) if len(t) >= 3}
                overlap = len(lower_content_tokens & src_tokens)
                if overlap:
                    boost *= 1.0 + min(0.36, 0.12 * overlap)
            return boost

        matrix = cached.get("matrix")
        if matrix is not None:
            import numpy as np
            if allowed_roles is not None or has_filters:
                indices = [
                    i
                    for i, r in enumerate(records)
                    if (allowed_roles is None or r[4] in allowed_roles) and passes_filters(r[1], r[3])
                ]
                if not indices:
                    return []
                active_records = [records[i] for i in indices]
                active_matrix = matrix[indices]
            else:
                active_records = records
                active_matrix = matrix

            q_vec = np.array(query_emb, dtype=np.float32)
            dot = np.dot(active_matrix, q_vec)
            norms = np.linalg.norm(active_matrix, axis=1) * np.linalg.norm(q_vec)
            norms[norms == 0.0] = 1e-9
            cos_scores = dot / norms

            dense_order = np.argsort(cos_scores)[::-1]
            scored_candidates = []
            for d_rank, idx in enumerate(dense_order, start=1):
                r_id, r_source, content, meta = active_records[idx][:4]
                cos_sim = float(cos_scores[idx])
                l_rank = lexical_ranks.get(r_id)
                base_rrf = (
                    (1.0 / (60.0 + d_rank))
                    + ((1.45 / (60.0 + l_rank)) if l_rank else 0.0)
                    + (0.018 * max(0.0, cos_sim))
                )
                boost = compute_evidence_boost(r_source, meta)
                scored_candidates.append({
                    "id": r_id,
                    "source": r_source,
                    "content": content,
                    "metadata": meta,
                    "score": cos_sim,
                    "rrf_score": base_rrf * boost,
                })

            scored_candidates.sort(key=lambda x: x["rrf_score"], reverse=True)

            source_seen: Dict[str, int] = {}
            diversified = []
            for item in scored_candidates[: max(top_k * 8, 60)]:
                src = item["source"]
                seen = source_seen.get(src, 0)
                source_seen[src] = seen + 1
                penalty = 1.0 if seen == 0 else (0.76 if seen == 1 else 0.58)
                adj = dict(item)
                adj["rrf_score"] = item["rrf_score"] * penalty
                diversified.append(adj)

            diversified.sort(key=lambda x: x["rrf_score"], reverse=True)
            return diversified[:top_k]

        # Fallback when numpy is unavailable
        raw_embs = cached.get("raw_embs", [])
        scored = []
        for (r_id, r_source, content, meta, doc_role), emb in zip(records, raw_embs):
            if allowed_roles is not None and doc_role not in allowed_roles:
                continue
            if not passes_filters(r_source, meta):
                continue
            score = cosine_similarity(query_emb, emb)
            l_rank = lexical_ranks.get(r_id)
            base_rrf = (1.0 / 61.0) + ((1.45 / (60.0 + l_rank)) if l_rank else 0.0) + (0.018 * max(0.0, score))
            boost = compute_evidence_boost(r_source, meta)
            scored.append({
                "id": r_id,
                "source": r_source,
                "content": content,
                "metadata": meta,
                "score": score,
                "rrf_score": base_rrf * boost,
            })

        scored.sort(key=lambda x: x.get("rrf_score", x["score"]), reverse=True)
        return scored[:top_k]

    def count(self) -> int:
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM neural_chunks")
            return cur.fetchone()[0]
        finally:
            conn.close()

    def clear(self):
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                conn.execute("DELETE FROM neural_chunks")
                conn.execute("DELETE FROM neural_chunks_fts")
            self.invalidate_cache()
        finally:
            conn.close()

if __name__ == "__main__":
    store = AthenaVectorStore()
    print(f"Athena Native Vector Store initialized. Total vectors: {store.count()}")
