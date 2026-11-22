"""Circle W3S sandbox transport: contract tests with a fake HTTP layer.

API facts (developers.circle.com, verified 2026-11-21; public-key shape verified
live against the sandbox): POST /v1/w3s/developer/transactions/transfer ->
{data:{id,state}}, 201 new / 200 idempotent replay; GET /v1/w3s/transactions/{id}
-> {data:{transaction:{...}}}; entitySecretCiphertext = base64(RSA-OAEP-SHA256
(MGF1-SHA256) over the 32 raw secret bytes), fresh per request; GET
/v1/w3s/config/entity/publicKey -> {data:{publicKey: PEM}}.
"""
import base64
import json
import os
import stat

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from api_node.circle_sandbox_transport import (
    CircleSandboxClient,
    CircleTransportError,
    FileEntitySecretProvider,
    SandboxOnlyError,
    SandboxSettlementDispatcher,
)
from api_node.circle_usdc_settlement import DurableIdempotencyStore, SettlementIntentState as S

API_KEY = "TEST_API_KEY:abc:def"
SECRET = bytes(range(32))
WALLET = "11111111-1111-4111-8111-111111111111"
TOKEN = "22222222-2222-4222-8222-222222222222"
RECIP = "0x" + "ab" * 20

_RSA = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = _RSA.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
).decode()


def _decrypt(b64: str) -> bytes:
    return _RSA.decrypt(
        base64.b64decode(b64),
        padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )


class FakeHttp:
    """Records requests; replies from a queue of (status, json) or raises."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": body})
        if url.endswith("/config/entity/publicKey"):
            return 200, {"data": {"publicKey": PEM}}
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def posts(self):
        return [c for c in self.calls if c["method"] == "POST"]


class StaticSecret:
    def get_entity_secret(self) -> bytes:
        return SECRET


def _client(http, **kw):
    return CircleSandboxClient(API_KEY, StaticSecret(), http=http, **kw)


# --- sandbox-only guards ------------------------------------------------------
@pytest.mark.parametrize("key", ["LIVE_API_KEY:a:b", "a:b:c", "", "TEST_API_KEY:onlytwo"])
def test_refuses_non_sandbox_keys(key):
    with pytest.raises(SandboxOnlyError):
        CircleSandboxClient(key, StaticSecret(), http=FakeHttp([]))


@pytest.mark.parametrize("chain", ["ARC", "BASE", "ETH", "arc-mainnet"])
def test_refuses_mainnet_chains(chain):
    c = _client(FakeHttp([]))
    with pytest.raises(SandboxOnlyError):
        c.create_transfer("33333333-3333-4333-8333-333333333333", WALLET, RECIP, "1.5",
                          token_address="0x" + "36" * 20, blockchain=chain)


# --- request contract ---------------------------------------------------------
def test_transfer_request_shape_and_fresh_ciphertext():
    http = FakeHttp([(201, {"data": {"id": "tx-1", "state": "INITIATED"}}),
                     (200, {"data": {"id": "tx-1", "state": "INITIATED"}})])
    c = _client(http)
    idem = "33333333-3333-4333-8333-333333333333"
    c.create_transfer(idem, WALLET, RECIP, "1.5", token_id=TOKEN)
    c.create_transfer(idem, WALLET, RECIP, "1.5", token_id=TOKEN)
    p1, p2 = http.posts()
    assert p1["url"] == "https://api.circle.com/v1/w3s/developer/transactions/transfer"
    assert p1["headers"]["Authorization"] == f"Bearer {API_KEY}"
    assert p1["headers"]["User-Agent"]
    b1, b2 = json.loads(p1["body"]), json.loads(p2["body"])
    assert {k: b1[k] for k in ("idempotencyKey", "walletId", "destinationAddress", "amounts", "tokenId", "feeLevel")} == {
        "idempotencyKey": idem, "walletId": WALLET, "destinationAddress": RECIP,
        "amounts": ["1.5"], "tokenId": TOKEN, "feeLevel": "MEDIUM"}
    assert "blockchain" not in b1  # mutually exclusive with tokenId
    assert _decrypt(b1["entitySecretCiphertext"]) == SECRET
    assert _decrypt(b2["entitySecretCiphertext"]) == SECRET
    assert b1["entitySecretCiphertext"] != b2["entitySecretCiphertext"]  # single-use


def test_get_transaction_unwraps_nested_transaction():
    http = FakeHttp([(200, {"data": {"transaction": {"id": "tx-1", "state": "COMPLETE"}}})])
    assert _client(http).get_transaction("tx-1") == {"id": "tx-1", "state": "COMPLETE"}
    assert http.calls[-1]["url"] == "https://api.circle.com/v1/w3s/transactions/tx-1"


def test_get_transaction_rejects_path_injection():
    with pytest.raises(ValueError):
        _client(FakeHttp([])).get_transaction("../config/entity/publicKey")


# --- entity secret provider ---------------------------------------------------
def test_file_secret_provider_requires_0600_and_32_bytes(tmp_path):
    f = tmp_path / "entity_secret.hex"
    f.write_text(SECRET.hex() + "\n")
    os.chmod(f, 0o644)
    with pytest.raises(PermissionError):
        FileEntitySecretProvider(f).get_entity_secret()
    os.chmod(f, 0o600)
    assert FileEntitySecretProvider(f).get_entity_secret() == SECRET
    f.write_text("abcd")
    with pytest.raises(ValueError):
        FileEntitySecretProvider(f).get_entity_secret()


# --- dispatcher: store state machine around the HTTP call ---------------------
def _store_with_intent(tmp_path, amount=1_500_000):
    store = DurableIdempotencyStore(tmp_path / "idem.db")
    key, _, _ = store.get_or_create("blk::0", RECIP, amount, chain_id=5042002, source_wallet_id=WALLET)
    return store, key


def _dispatch(tmp_path, replies, amount=1_500_000):
    store, key = _store_with_intent(tmp_path, amount)
    http = FakeHttp(replies)
    d = SandboxSettlementDispatcher(store, _client(http), wallet_id=WALLET, token_id=TOKEN)
    return store, key, http, d, d.dispatch("blk::0")


def test_dispatch_accepted_persists_gateway_id(tmp_path):
    store, key, http, d, r = _dispatch(tmp_path, [(201, {"data": {"id": "tx-1", "state": "INITIATED"}})])
    intent = store.get_intent("blk::0")
    assert intent["status"] == "PENDING" and intent["gateway_tx_id"] == "tx-1"
    assert json.loads(http.posts()[0]["body"])["idempotencyKey"] == key
    assert json.loads(http.posts()[0]["body"])["amounts"] == ["1.5"]


def test_dispatch_marks_submitted_before_http(tmp_path):
    seen = {}
    store, key = _store_with_intent(tmp_path)

    def http(method, url, headers, body, timeout):
        if url.endswith("/publicKey"):
            return 200, {"data": {"publicKey": PEM}}
        seen["status"] = store.get_intent("blk::0")["status"]
        return 201, {"data": {"id": "tx-1", "state": "INITIATED"}}

    SandboxSettlementDispatcher(store, _client(http), wallet_id=WALLET, token_id=TOKEN).dispatch("blk::0")
    assert seen["status"] == "REQUEST_SUBMITTED"


@pytest.mark.parametrize("reply", [CircleTransportError("timeout"), (502, {"code": 1, "message": "bad gateway"}), (500, None)])
def test_dispatch_ambiguous_outcome_requires_reconciliation(tmp_path, reply):
    store, *_ = _dispatch(tmp_path, [reply])
    assert store.get_intent("blk::0")["status"] == "RECONCILIATION_REQUIRED"


def test_dispatch_4xx_is_definitive_failure(tmp_path):
    store, *_ = _dispatch(tmp_path, [(400, {"code": 2, "message": "invalid wallet"})])
    intent = store.get_intent("blk::0")
    assert intent["status"] == "FAILED" and "invalid wallet" in intent["failure_reason"]


def test_dispatch_refuses_non_fresh_intent(tmp_path):
    store, key, http, d, _ = _dispatch(tmp_path, [(201, {"data": {"id": "tx-1", "state": "INITIATED"}})])
    with pytest.raises(RuntimeError):
        d.dispatch("blk::0")
    assert len(http.posts()) == 1  # never double-submits


def test_dispatch_refuses_intent_bound_to_other_wallet(tmp_path):
    store, key = _store_with_intent(tmp_path)
    d = SandboxSettlementDispatcher(store, _client(FakeHttp([])), wallet_id="99999999-9999-4999-8999-999999999999", token_id=TOKEN)
    with pytest.raises(RuntimeError, match="wallet"):
        d.dispatch("blk::0")


# --- dispatcher: polling / reconciliation -------------------------------------
def _accepted(tmp_path, poll_replies):
    return _dispatch(tmp_path, [(201, {"data": {"id": "tx-1", "state": "INITIATED"}})] + poll_replies)


def _txn(state, **kw):
    t = {"id": "tx-1", "state": state, "amounts": ["1.5"], "destinationAddress": RECIP}
    t.update(kw)
    return (200, {"data": {"transaction": t}})


def test_poll_complete_confirms_with_tx_hash(tmp_path):
    store, key, http, d, _ = _accepted(tmp_path, [_txn("COMPLETE", txHash="0xfeed")])
    r = d.poll("blk::0")
    assert r["status"] == "CONFIRMED"
    assert store.get_intent("blk::0")["status"] == "CONFIRMED"
    assert store.get_intent("blk::0")["tx_hash"] == "0xfeed"


@pytest.mark.parametrize("state", ["INITIATED", "QUEUED", "CLEARED", "SENT", "STUCK", "CONFIRMED"])
def test_poll_non_terminal_stays_pending(tmp_path, state):
    store, *_, d, _ = _accepted(tmp_path, [_txn(state)])
    assert d.poll("blk::0")["status"] == "PENDING"
    assert store.get_intent("blk::0")["status"] == "PENDING"


@pytest.mark.parametrize("state", ["FAILED", "DENIED", "CANCELLED"])
def test_poll_terminal_failure(tmp_path, state):
    store, *_, d, _ = _accepted(tmp_path, [_txn(state, errorReason="FAILED_ON_CHAIN")])
    assert d.poll("blk::0")["status"] == "FAILED"
    assert store.get_intent("blk::0")["status"] == "FAILED"


@pytest.mark.parametrize("bad", [{"amounts": ["1.4"]}, {"destinationAddress": "0x" + "ee" * 20}, {"id": "tx-OTHER"}])
def test_poll_mismatched_completion_is_not_confirmed(tmp_path, bad):
    store, *_, d, _ = _accepted(tmp_path, [_txn("COMPLETE", txHash="0xfeed", **bad)])
    assert d.poll("blk::0")["status"] == "RECONCILIATION_REQUIRED"
    assert store.get_intent("blk::0")["status"] == "RECONCILIATION_REQUIRED"


def test_recover_lost_response_replays_same_idempotency_key(tmp_path):
    store, key, http, d, _ = _dispatch(
        tmp_path,
        [CircleTransportError("connection reset"),
         (200, {"data": {"id": "tx-1", "state": "SENT"}})],  # Circle returns the original txn
    )
    assert store.get_intent("blk::0")["status"] == "RECONCILIATION_REQUIRED"
    r = d.recover("blk::0")
    first, second = (json.loads(p["body"]) for p in http.posts())
    assert first["idempotencyKey"] == second["idempotencyKey"] == key
    assert r["status"] == "PENDING"
    assert store.get_intent("blk::0")["gateway_tx_id"] == "tx-1"


def test_recover_refuses_intent_that_has_gateway_id(tmp_path):
    store, key, http, d, _ = _accepted(tmp_path, [])
    with pytest.raises(RuntimeError):
        d.recover("blk::0")
