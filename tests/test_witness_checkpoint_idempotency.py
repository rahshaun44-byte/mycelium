"""Witness checkpoint semantics: history is append-only.

- identical retransmission  -> acknowledged with the ORIGINAL receipt, nothing rewritten
- newer valid checkpoint    -> accepted
- older checkpoint          -> 409 rollback
- same sequence, other hash -> 409 fork, stored row untouched
"""
import sqlite3

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from fastapi.testclient import TestClient

import api_node.main as main

NODE = "pixel-11-pro"
HEAD_A = "a" * 64
HEAD_B = "b" * 64
URL = "/api/v1/audit/checkpoint"


@pytest.fixture
def witness(tmp_path, monkeypatch):
    # Yoga witness Ed25519 key at the path the handler reads (~/quantum-flex/keys).
    monkeypatch.setenv("HOME", str(tmp_path))
    key_dir = tmp_path / "quantum-flex" / "keys"
    key_dir.mkdir(parents=True)
    (key_dir / "ed25519_private.pem").write_bytes(
        ed25519.Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )

    node_key = ec.generate_private_key(ec.SECP256R1())
    node_pem = node_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()

    db = tmp_path / "witness.sqlite"
    monkeypatch.setattr(main, "WITNESS_DB_PATH", db)
    monkeypatch.setattr(main, "get_node_public_key_pem", lambda n: node_pem if n == NODE else None)
    monkeypatch.setattr(main, "is_node_revoked", lambda n: False)
    main._init_witness_db()

    def post(sequence, head, timestamp=1795000000):
        canonical = (
            f"QF-CHECKPOINT-v1\nNODE_ID:{NODE}\nSEQUENCE:{sequence}\n"
            f"TIMESTAMP:{timestamp}\nHEAD_HASH:{head}"
        )
        # ECDSA is randomized: every retransmission carries a fresh signature.
        sig = node_key.sign(canonical.encode(), ec.ECDSA(hashes.SHA256())).hex()
        return TestClient(main.app).post(URL, json={
            "node_id": NODE, "sequence": sequence, "timestamp": timestamp,
            "head_hash": head, "signature_der_hex": sig,
        })

    def rows():
        with sqlite3.connect(db) as c:
            return c.execute(
                "SELECT * FROM witness_checkpoints WHERE node_id=? ORDER BY sequence", (NODE,)
            ).fetchall()

    return post, rows


def test_identical_retransmission_returns_original_receipt_and_rewrites_nothing(witness, monkeypatch):
    post, rows = witness
    first = post(6604, HEAD_A)
    assert first.status_code == 200 and first.json()["status"] == "ACCEPTED"
    stored = rows()

    monkeypatch.setattr(main.time, "time", lambda: 1999999999)  # a later clock must not leak in
    again = post(6604, HEAD_A)

    assert again.status_code == 200
    body = again.json()
    assert body["status"] == "DUPLICATE"
    assert body["decision"] == "ALLOW"
    assert body["witness_timestamp"] == first.json()["witness_timestamp"]
    assert body["witness_signature_hex"] == first.json()["witness_signature_hex"]
    assert body["canonical_receipt"] == first.json()["canonical_receipt"]
    assert rows() == stored


def test_newer_checkpoint_is_accepted(witness):
    post, rows = witness
    assert post(6604, HEAD_A).status_code == 200
    newer = post(6605, HEAD_B)
    assert newer.status_code == 200 and newer.json()["status"] == "ACCEPTED"
    assert [r[1] for r in rows()] == [6604, 6605]


def test_older_checkpoint_is_rejected_as_rollback(witness):
    post, rows = witness
    assert post(6604, HEAD_A).status_code == 200
    stored = rows()
    old = post(6603, HEAD_B)
    assert old.status_code == 409
    assert "ROLLBACK" in old.json()["detail"]
    assert rows() == stored


def test_same_sequence_different_hash_is_fork_and_leaves_history(witness):
    post, rows = witness
    assert post(6604, HEAD_A).status_code == 200
    stored = rows()
    fork = post(6604, HEAD_B)
    assert fork.status_code == 409
    assert "FORK" in fork.json()["detail"]
    assert rows() == stored


def test_checks_run_under_the_write_lock(witness, monkeypatch):
    """Another process mid-write holds the lock with a competing checkpoint.
    The witness must not evaluate rollback/fork against stale state: it gets
    no lock, records nothing, and asks the node to retry."""
    post, rows = witness
    assert post(6604, HEAD_A).status_code == 200
    stored = rows()
    monkeypatch.setattr(main, "WITNESS_DB_LOCK_TIMEOUT_S", 0.1)

    holder = sqlite3.connect(main.WITNESS_DB_PATH, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute(
        "INSERT INTO witness_checkpoints VALUES (?, 6605, 1, ?, 'x', 1, 'x')", (NODE, HEAD_B)
    )
    try:
        racing = post(6605, HEAD_A)
        assert racing.status_code == 503
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert rows() == stored
