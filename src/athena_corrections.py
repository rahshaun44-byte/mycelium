"""Athena correction trust: an owner-approved registry, never caller-declared metadata.

Retrieval v2 (parked) boosted any chunk whose metadata said kind=correction, a label the
ingesting caller chooses. This module is the replacement contract:

- strip_trust_metadata(): /ingest removes trust-claiming keys before storing a chunk.
- is_registered_correction(): a chunk counts as a correction only if the sha256 of its exact
  text is in athena_correction_registry (migration 011, append-only, owner-approved rows).
  Any lookup failure means "not registered" (fail closed).
"""
import hashlib
from typing import Any, Callable, Dict, List, Tuple

TRUST_METADATA_KEYS = {"kind", "evidence_type", "signed", "signature", "verified",
                       "runtime_kem_verified", "epistemic_tier"}


def strip_trust_metadata(meta: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    meta = dict(meta or {})
    stripped = sorted(k for k in meta if k in TRUST_METADATA_KEYS)
    if str(meta.get("status", "")).upper() == "VERIFIED":
        stripped = sorted(stripped + ["status"])
    return {k: v for k, v in meta.items() if k not in stripped}, stripped


def content_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _default_connect():
    # athena-node's environment (athena_reader.env) provides DB_USER/DB_PASSWORD; ATHENA_DB_* is
    # accepted first for callers that set it. athena_reader has SELECT on the registry.
    import os
    import psycopg2
    return psycopg2.connect(dbname=os.environ.get("DB_NAME", "telemetry"), host="127.0.0.1", port=5432,
                            user=os.environ.get("ATHENA_DB_USER") or os.environ["DB_USER"],
                            password=os.environ.get("ATHENA_DB_PASSWORD") or os.environ["DB_PASSWORD"])


def registered_hashes(connect: Callable = _default_connect) -> set:
    """Every registered content_sha256. Raises on failure; callers must treat that as "none"."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT content_sha256 FROM athena_correction_registry")
        return {row[0] for row in cur.fetchall()}


def is_registered_correction(text: str, connect: Callable = _default_connect) -> bool:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM athena_correction_registry WHERE content_sha256 = %s", (content_sha256(text),))
            return cur.fetchone() is not None
    except Exception:  # noqa: BLE001 - unreachable registry is "not registered", never "trusted"
        return False
