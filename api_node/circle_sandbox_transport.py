"""
Circle Developer-Controlled Wallets (W3S) transport -- SANDBOX ONLY.

This module talks to Circle's real API but refuses anything that is not a
sandbox credential (``TEST_API_KEY:...``) or a testnet chain. It exists so the
settlement state machine can be exercised end to end before mainnet is
commissioned; ``QuantumFlexUSDCSettler.dispatch_live_transfer`` stays
fail-closed and is not wired to this module.

API contract (developers.circle.com, verified 2026-11-21; the public-key shape
was verified live against the sandbox the same day):
  POST /v1/w3s/developer/transactions/transfer  -> 201 new / 200 idempotent replay,
       body {"data": {"id", "state"}}
  GET  /v1/w3s/transactions/{id}                -> {"data": {"transaction": {...}}}
  GET  /v1/w3s/config/entity/publicKey          -> {"data": {"publicKey": "<PEM>"}}
  entitySecretCiphertext = base64(RSA-OAEP, SHA-256 hash and MGF1, over the
       32 raw entity-secret bytes); single-use, so a fresh one per request.
  Transaction states: INITIATED CLEARED QUEUED SENT STUCK CONFIRMED (non-terminal;
       Arc skips CONFIRMED), COMPLETE (terminal success), FAILED DENIED
       CANCELLED (terminal failure).
Circle's CDN rejects requests without a User-Agent, so one is always sent.
"""

from __future__ import annotations

import base64
import json
import os
import re
import stat
import time
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Protocol, Tuple

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from api_node.circle_usdc_settlement import (
    USDC_ERC20_DECIMALS,
    DurableIdempotencyStore,
    SettlementIntentState,
    classify_gateway_http_response,
    scale_to_micro_usdc,
)

CIRCLE_BASE_URL = "https://api.circle.com"
USER_AGENT = "qf-settlement-client/1.0"
SANDBOX_KEY_PREFIX = "TEST_API_KEY:"
SANDBOX_CHAINS = frozenset({"ARC-TESTNET", "BASE-SEPOLIA", "ETH-SEPOLIA"})
ARC_TESTNET_CHAIN_ID = 5042002

_PENDING_STATES = frozenset({"INITIATED", "CLEARED", "QUEUED", "SENT", "STUCK", "CONFIRMED"})
_FAILED_STATES = frozenset({"FAILED", "DENIED", "CANCELLED"})
_TX_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_EVM_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")

# (method, url, headers, body_or_None, timeout) -> (status_code, parsed_json_or_None)
HttpFn = Callable[[str, str, Dict[str, str], Optional[str], float], Tuple[int, Optional[Dict[str, Any]]]]


class SandboxOnlyError(RuntimeError):
    """Raised when a production credential or mainnet chain reaches the sandbox transport."""


class CircleTransportError(RuntimeError):
    """Network-level failure: the request may or may not have reached Circle."""


class EntitySecretProvider(Protocol):
    def get_entity_secret(self) -> bytes: ...


class FileEntitySecretProvider:
    """Reads a 64-hex-char entity secret from a 0600 file on every call.

    Stand-in for a hardware-backed provider (Vault Transit / StrongBox); the
    secret is never cached on the instance.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def get_entity_secret(self) -> bytes:
        mode = stat.S_IMODE(os.stat(self.path).st_mode)
        if mode & 0o077:
            raise PermissionError(f"{self.path} must not be group/world accessible (mode {oct(mode)})")
        raw = self.path.read_text(encoding="utf-8").strip()
        try:
            secret = bytes.fromhex(raw)
        except ValueError as exc:
            raise ValueError("entity secret file is not hex") from exc
        if len(secret) != 32:
            raise ValueError("entity secret must be exactly 32 bytes (64 hex characters)")
        return secret


def _urllib_http(method: str, url: str, headers: Dict[str, str], body: Optional[str], timeout: float):
    data = body.encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = None  # e.g. CDN HTML lockout page
        return exc.code, parsed
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CircleTransportError(str(exc)) from exc


def micro_usdc_to_decimal_string(micro: int) -> str:
    """1500000 -> "1.5"; exact, no float."""
    whole, frac = divmod(int(micro), 10**USDC_ERC20_DECIMALS)
    frac_s = f"{frac:0{USDC_ERC20_DECIMALS}d}".rstrip("0")
    return f"{whole}.{frac_s}" if frac_s else str(whole)


class CircleSandboxClient:
    def __init__(
        self,
        api_key: str,
        secret_provider: EntitySecretProvider,
        *,
        http: HttpFn = _urllib_http,
        base_url: str = CIRCLE_BASE_URL,
        timeout: float = 20.0,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.startswith(SANDBOX_KEY_PREFIX) or api_key.count(":") != 2:
            raise SandboxOnlyError("Circle sandbox transport accepts only TEST_API_KEY:<id>:<secret> credentials")
        self._api_key = api_key
        self._secrets = secret_provider
        self._http = http
        self._base = base_url.rstrip("/")
        self._timeout = timeout
        self._public_key = None

    # -- plumbing --
    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }

    def _request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None):
        payload = json.dumps(body, separators=(",", ":")) if body is not None else None
        return self._http(method, f"{self._base}{path}", self._headers(), payload, self._timeout)

    def _entity_public_key(self):
        if self._public_key is None:
            status, data = self._request("GET", "/v1/w3s/config/entity/publicKey")
            pem = ((data or {}).get("data") or {}).get("publicKey") if status == 200 else None
            if not pem:
                raise CircleTransportError(f"could not fetch entity public key (HTTP {status})")
            self._public_key = serialization.load_pem_public_key(pem.encode("utf-8"))
        return self._public_key

    def entity_secret_ciphertext(self) -> str:
        """Fresh single-use ciphertext (RSA-OAEP randomises every encryption)."""
        secret = self._secrets.get_entity_secret()
        if len(secret) != 32:
            raise ValueError("entity secret must be 32 bytes")
        ct = self._entity_public_key().encrypt(
            secret,
            padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
        )
        return base64.b64encode(ct).decode("ascii")

    # -- API --
    def create_transfer(
        self,
        idempotency_key: str,
        wallet_id: str,
        destination_address: str,
        amount: str,
        *,
        token_id: Optional[str] = None,
        token_address: Optional[str] = None,
        blockchain: Optional[str] = None,
        fee_level: str = "MEDIUM",
    ) -> Tuple[int, Optional[Dict[str, Any]]]:
        if not _EVM_ADDRESS_RE.match(destination_address or ""):
            raise ValueError(f"invalid destination address {destination_address!r}")
        if token_id and (token_address or blockchain):
            raise ValueError("tokenId is mutually exclusive with tokenAddress/blockchain")
        if not token_id:
            if not token_address or not blockchain:
                raise ValueError("provide token_id, or token_address with blockchain")
            if blockchain not in SANDBOX_CHAINS:
                raise SandboxOnlyError(f"blockchain {blockchain!r} is not a sandbox chain")
        scale_to_micro_usdc(amount)  # validates exact 6-dp positive amount
        if fee_level not in {"LOW", "MEDIUM", "HIGH"}:
            raise ValueError("fee_level must be LOW, MEDIUM or HIGH")
        body: Dict[str, Any] = {
            "idempotencyKey": idempotency_key,
            "entitySecretCiphertext": self.entity_secret_ciphertext(),
            "walletId": wallet_id,
            "destinationAddress": destination_address,
            "amounts": [amount],
            "feeLevel": fee_level,
        }
        if token_id:
            body["tokenId"] = token_id
        else:
            body["tokenAddress"] = token_address
            body["blockchain"] = blockchain
        return self._request("POST", "/v1/w3s/developer/transactions/transfer", body)

    def create_wallets(
        self,
        wallet_set_id: str,
        blockchain: str,
        idempotency_key: str,
        *,
        count: int = 1,
        name: Optional[str] = None,
    ) -> list:
        """Creates EOA wallets on a sandbox chain. Reusing idempotency_key returns the same wallets."""
        if blockchain not in SANDBOX_CHAINS:
            raise SandboxOnlyError(f"blockchain {blockchain!r} is not a sandbox chain")
        if not 1 <= count <= 20:
            raise ValueError("count must be 1..20")
        body: Dict[str, Any] = {
            "idempotencyKey": idempotency_key,
            "entitySecretCiphertext": self.entity_secret_ciphertext(),
            "walletSetId": wallet_set_id,
            "blockchains": [blockchain],
            "count": count,
            "accountType": "EOA",
        }
        if name:
            body["metadata"] = [{"name": name}]
        status, data = self._request("POST", "/v1/w3s/developer/wallets", body)
        wallets = ((data or {}).get("data") or {}).get("wallets") if status in (200, 201) else None
        if not isinstance(wallets, list):
            raise CircleTransportError(f"create wallets failed (HTTP {status}): {(data or {}).get('message')}")
        return wallets

    def list_wallets(self, wallet_set_id: Optional[str] = None) -> list:
        path = "/v1/w3s/wallets?pageSize=50" + (f"&walletSetId={wallet_set_id}" if wallet_set_id else "")
        status, data = self._request("GET", path)
        if status != 200:
            raise CircleTransportError(f"list wallets failed (HTTP {status})")
        return ((data or {}).get("data") or {}).get("wallets") or []

    def get_balances(self, wallet_id: str) -> Dict[str, Dict[str, Any]]:
        """tokenId -> {symbol, decimals, amount (Circle's string), base_units (exact int)}."""
        if not _TX_ID_RE.match(wallet_id or ""):
            raise ValueError(f"invalid wallet id {wallet_id!r}")
        status, data = self._request("GET", f"/v1/w3s/wallets/{wallet_id}/balances")
        if status != 200:
            raise CircleTransportError(f"get balances failed (HTTP {status})")
        out: Dict[str, Dict[str, Any]] = {}
        for b in ((data or {}).get("data") or {}).get("tokenBalances") or []:
            tok = b.get("token") or {}
            dec = int(tok.get("decimals", 0))
            amt = str(b.get("amount", "0"))
            out[tok.get("id")] = {
                "symbol": tok.get("symbol"),
                "decimals": dec,
                "amount": amt,
                "base_units": int(Decimal(amt).scaleb(dec)),
            }
        return out

    def get_transaction(self, tx_id: str) -> Dict[str, Any]:
        if not _TX_ID_RE.match(tx_id or ""):
            raise ValueError(f"invalid transaction id {tx_id!r}")
        status, data = self._request("GET", f"/v1/w3s/transactions/{tx_id}")
        if status != 200:
            raise CircleTransportError(f"get transaction {tx_id} failed (HTTP {status})")
        txn = ((data or {}).get("data") or {}).get("transaction")
        if not isinstance(txn, dict):
            raise CircleTransportError("malformed get-transaction response")
        return txn


class SandboxSettlementDispatcher:
    """Drives a persisted intent through Circle without ever double-submitting.

    Invariants:
      * The store moves to REQUEST_SUBMITTED before the HTTP call, so a crash
        mid-call always leaves an intent that reconciliation will pick up.
      * Only an INTENT_PERSISTED intent is dispatched; retries go through
        recover(), which replays the SAME idempotency key (Circle returns the
        original transaction instead of creating a new one).
      * A gateway answer that disagrees with the stored intent (amount,
        recipient, transaction id) never confirms; it parks the intent in
        RECONCILIATION_REQUIRED for a human.
    """

    def __init__(
        self,
        store: DurableIdempotencyStore,
        client: CircleSandboxClient,
        *,
        wallet_id: str,
        token_id: str,
        chain_id: int = ARC_TESTNET_CHAIN_ID,
        source_address: Optional[str] = None,
    ) -> None:
        self.source_address = source_address.lower() if source_address else None
        self.store = store
        self.client = client
        self.wallet_id = wallet_id
        self.token_id = token_id
        self.chain_id = chain_id

    def _intent(self, intent_key: str) -> Dict[str, Any]:
        intent = self.store.get_intent(intent_key)
        if not intent:
            raise KeyError(f"intent {intent_key!r} not found")
        expected_fp = DurableIdempotencyStore.compute_fingerprint(
            intent["recipient"], intent["amount_micro_usdc"], chain_id=self.chain_id, source_wallet_id=self.wallet_id
        )
        if intent["payload_fingerprint"] != expected_fp:
            raise RuntimeError(
                f"intent {intent_key!r} is not bound to wallet {self.wallet_id} on chain {self.chain_id}"
            )
        return intent

    def _status(self, intent_key: str) -> SettlementIntentState:
        return DurableIdempotencyStore._parse_status(self.store.get_intent(intent_key)["status"])

    def _move(self, intent_key: str, to: SettlementIntentState, **kw) -> None:
        current = self._status(intent_key)
        if current is not to:
            self.store.transition_state(intent_key, current, to, **kw)

    def _apply_create_response(self, intent_key: str, status: int, data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        cls = classify_gateway_http_response(status, None)
        if cls is SettlementIntentState.FAILED:
            reason = ((data or {}).get("message")) or f"HTTP {status}"
            self._move(intent_key, SettlementIntentState.FAILED, failure_reason=f"gateway rejected: {reason}")
            return {"status": "FAILED", "reason": reason}
        if cls is SettlementIntentState.RECONCILIATION_REQUIRED:
            self._move(intent_key, SettlementIntentState.RECONCILIATION_REQUIRED, failure_reason=f"HTTP {status}")
            return {"status": "RECONCILIATION_REQUIRED", "reason": f"HTTP {status}"}
        tx = (data or {}).get("data") or {}
        tx_id = tx.get("id")
        if not tx_id:
            self._move(intent_key, SettlementIntentState.RECONCILIATION_REQUIRED, failure_reason="2xx without transaction id")
            return {"status": "RECONCILIATION_REQUIRED", "reason": "2xx without transaction id"}
        self.store.record_gateway_tx_id(intent_key, tx_id)
        self._move(intent_key, SettlementIntentState.PENDING)
        return {"status": "PENDING", "gateway_tx_id": tx_id, "gateway_state": tx.get("state")}

    def _submit(self, intent_key: str, intent: Dict[str, Any]) -> Dict[str, Any]:
        try:
            status, data = self.client.create_transfer(
                intent["idempotency_key"],
                self.wallet_id,
                intent["recipient"],
                micro_usdc_to_decimal_string(intent["amount_micro_usdc"]),
                token_id=self.token_id,
            )
        except CircleTransportError as exc:
            self._move(intent_key, SettlementIntentState.RECONCILIATION_REQUIRED, failure_reason=f"transport: {exc}")
            return {"status": "RECONCILIATION_REQUIRED", "reason": str(exc)}
        return self._apply_create_response(intent_key, status, data)

    def dispatch(self, intent_key: str) -> Dict[str, Any]:
        intent = self._intent(intent_key)
        if self._status(intent_key) is not SettlementIntentState.INTENT_PERSISTED:
            raise RuntimeError(f"intent {intent_key!r} is {intent['status']}; use poll() or recover()")
        if self.source_address and intent["recipient"].lower() == self.source_address:
            raise RuntimeError(f"intent {intent_key!r} is a self-transfer; refusing to dispatch")
        self.store.transition_state(intent_key, SettlementIntentState.INTENT_PERSISTED, SettlementIntentState.REQUEST_SUBMITTED)
        return self._submit(intent_key, intent)

    def recover(self, intent_key: str) -> Dict[str, Any]:
        """Resolve a lost response by replaying the SAME idempotency key."""
        intent = self._intent(intent_key)
        state = self._status(intent_key)
        if intent["gateway_tx_id"]:
            raise RuntimeError(f"intent {intent_key!r} already has gateway transaction; use poll()")
        if state not in {SettlementIntentState.REQUEST_SUBMITTED, SettlementIntentState.RECONCILIATION_REQUIRED}:
            raise RuntimeError(f"intent {intent_key!r} is {state.value}; nothing to recover")
        return self._submit(intent_key, intent)

    def poll(self, intent_key: str) -> Dict[str, Any]:
        intent = self._intent(intent_key)
        tx_id = intent["gateway_tx_id"]
        if not tx_id:
            raise RuntimeError(f"intent {intent_key!r} has no gateway transaction; use recover()")
        state = self._status(intent_key)
        if state in {SettlementIntentState.CONFIRMED, SettlementIntentState.FAILED}:
            return {"status": state.value}
        try:
            txn = self.client.get_transaction(tx_id)
        except CircleTransportError as exc:
            return {"status": state.value, "reason": f"poll failed: {exc}"}

        conflict = None
        if txn.get("id") != tx_id:
            conflict = "transaction id mismatch"
        elif str(txn.get("destinationAddress", "")).lower() != intent["recipient"].lower():
            conflict = "recipient mismatch"
        else:
            amounts = txn.get("amounts") or []
            try:
                if len(amounts) != 1 or scale_to_micro_usdc(amounts[0]) != intent["amount_micro_usdc"]:
                    conflict = "amount mismatch"
            except ValueError:
                conflict = "amount malformed"
        if conflict:
            self._move(intent_key, SettlementIntentState.RECONCILIATION_REQUIRED, failure_reason=f"gateway {conflict}")
            return {"status": "RECONCILIATION_REQUIRED", "reason": conflict}

        gstate = str(txn.get("state", "")).upper()
        if gstate == "COMPLETE":
            self._move(intent_key, SettlementIntentState.CONFIRMED, tx_hash=txn.get("txHash"))
            return {"status": "CONFIRMED", "tx_hash": txn.get("txHash")}
        if gstate in _FAILED_STATES:
            self._move(intent_key, SettlementIntentState.FAILED,
                       failure_reason=f"gateway {gstate}: {txn.get('errorReason') or 'no reason'}")
            return {"status": "FAILED", "reason": txn.get("errorReason")}
        if gstate in _PENDING_STATES:
            if state is SettlementIntentState.RECONCILIATION_REQUIRED:
                self._move(intent_key, SettlementIntentState.PENDING)
            return {"status": "PENDING", "gateway_state": gstate}
        self._move(intent_key, SettlementIntentState.RECONCILIATION_REQUIRED, failure_reason=f"unknown gateway state {gstate!r}")
        return {"status": "RECONCILIATION_REQUIRED", "reason": f"unknown state {gstate!r}"}

    def wait(
        self,
        intent_key: str,
        *,
        timeout_s: float = 120.0,
        initial_interval_s: float = 1.0,
        max_interval_s: float = 15.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> Dict[str, Any]:
        """Polls with exponential backoff until CONFIRMED/FAILED/RECONCILIATION_REQUIRED or timeout.
        A timeout changes nothing in the store; the intent stays PENDING for a later poll()."""
        deadline = clock() + timeout_s
        interval = initial_interval_s
        while True:
            result = self.poll(intent_key)
            if result["status"] in {"CONFIRMED", "FAILED", "RECONCILIATION_REQUIRED"}:
                return result
            if clock() + interval > deadline:
                return {**result, "timed_out": True}
            sleep(interval)
            interval = min(interval * 2, max_interval_s)
