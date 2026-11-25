"""Correction trust comes from the owner-approved registry, never from caller metadata."""
import hashlib

from src import athena_corrections as ac


def test_caller_trust_labels_are_stripped():
    clean, stripped = ac.strip_trust_metadata(
        {"kind": "correction", "signed": True, "epistemic_tier": "T1_VERIFIED", "status": "VERIFIED",
         "hostname": "yoga", "verdict": "ADMIT"})
    assert clean == {"hostname": "yoga", "verdict": "ADMIT"}
    assert stripped == ["epistemic_tier", "kind", "signed", "status"]


def test_ordinary_status_is_kept():
    clean, stripped = ac.strip_trust_metadata({"status": "PULSE_OK"})
    assert clean == {"status": "PULSE_OK"} and stripped == []


def test_registry_lookup_is_by_exact_content_hash():
    text = "CORRECTION: telemetry KEM was ML-KEM-768, configured, runtime unverified."
    registered = {hashlib.sha256(text.encode("utf-8")).hexdigest()}

    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, params): self.h = params[0]
        def fetchone(self): return (1,) if self.h in registered else None
    class Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def cursor(self): return Cur()

    assert ac.is_registered_correction(text, connect=Conn) is True
    assert ac.is_registered_correction(text + " ", connect=Conn) is False  # one byte changes it
    assert ac.is_registered_correction("caller says this is a correction", connect=Conn) is False


def test_registry_unreachable_means_not_registered():
    def broken():
        raise RuntimeError("db down")
    assert ac.is_registered_correction("anything", connect=broken) is False


def test_registry_loader_uses_athena_node_credentials(monkeypatch):
    """athena-node's environment provides DB_USER/DB_PASSWORD (athena_reader), not ATHENA_DB_*."""
    seen = {}

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return self

        def execute(self, sql, params=None):
            seen["sql"] = sql

        def fetchall(self):
            return [("a" * 64,)]

    def fake_connect(**kw):
        seen.update(kw)
        return Conn()

    import psycopg2
    monkeypatch.setattr(psycopg2, "connect", fake_connect)
    for k in ("ATHENA_DB_USER", "ATHENA_DB_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DB_USER", "athena_reader")
    monkeypatch.setenv("DB_PASSWORD", "pw")
    assert ac.registered_hashes() == {"a" * 64}
    assert seen["user"] == "athena_reader" and "athena_correction_registry" in seen["sql"]
