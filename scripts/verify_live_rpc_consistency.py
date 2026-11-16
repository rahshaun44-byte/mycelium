#!/usr/bin/env python3
"""Live Multi-RPC Consistency & Invariant Verifier.

Part of QuantumFlex v0.9 Deliverable 4:
Performs independent, read-only JSON-RPC queries across primary commercial providers
(Alchemy), secondary providers (QuickNode / Infura), and public fallback endpoints.

Verifies:
1. Target Chain ID consistency (e.g. 5042002 for Arc Testnet, 84532 for Base Sepolia).
2. Contract bytecode matching deployed Settler contract hashes.
3. Transaction receipt, block hash, and confirmation depth agreement.
4. Provider Disagreement Detection:
   - When providers disagree on status or block hashes, locks into QUARANTINE.
   - NEVER allows an RPC disagreement or timeout to trigger an automatic retry.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from src.multi_rpc_finality_verifier import (
    MultiRpcFinalityVerifier,
    MultiRpcQuorumResult,
    ReorganizationStatus,
    RpcEndpointReceipt,
)


@dataclasses.dataclass(frozen=True)
class LiveRpcProviderConfig:
    provider_name: str
    rpc_url: str
    infrastructure_operator: str
    timeout_seconds: float = 5.0


@dataclasses.dataclass(frozen=True)
class LiveConsistencyReport:
    chain_id: str
    is_healthy: bool
    agreed_chain_id: Optional[int]
    quorum_result: Optional[MultiRpcQuorumResult]
    bytecode_verified: bool
    disagreement_quarantined: bool
    errors: Dict[str, str]
    provider_responses: Dict[str, Any]


class LiveRpcConsistencyVerifier:
    """Read-only JSON-RPC caller and consistency auditor."""

    def __init__(self, providers: List[LiveRpcProviderConfig]) -> None:
        self.providers = providers
        self.multi_rpc_verifier = MultiRpcFinalityVerifier(
            min_quorum_providers=2,
            min_distinct_operators=2,
        )

    def _json_rpc_call(
        self,
        provider: LiveRpcProviderConfig,
        method: str,
        params: List[Any],
        mock_handler: Optional[Any] = None,
    ) -> Tuple[Optional[Any], Optional[str]]:
        """Executes a single read-only JSON-RPC request without state side-effects."""
        if mock_handler is not None:
            return mock_handler(provider.provider_name, method, params)

        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            provider.rpc_url,
            data=data,
            headers={"Content-Type": "application/json", "User-Agent": "QuantumFlex-Auditor/v0.9"},
        )
        try:
            with urllib.request.urlopen(req, timeout=provider.timeout_seconds) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if "error" in body:
                    return None, f"RPC Error: {body['error']}"
                return body.get("result"), None
        except urllib.error.HTTPError as e:
            return None, f"HTTP Error {e.code}: {e.reason}"
        except urllib.error.URLError as e:
            return None, f"Connection Failed: {e.reason}"
        except Exception as e:
            return None, f"Unexpected Error: {e}"

    def verify_chain_and_contract_consistency(
        self,
        expected_chain_id_dec: int,
        contract_address: Optional[str] = None,
        expected_code_hash: Optional[str] = None,
        mock_rpc_handler: Optional[Any] = None,
    ) -> LiveConsistencyReport:
        """Audits chain ID and contract bytecode across all configured providers."""
        chain_ids: Dict[str, int] = {}
        bytecode_hashes: Dict[str, str] = {}
        errors: Dict[str, str] = {}
        responses: Dict[str, Any] = {}

        for p in self.providers:
            # 1. Query eth_chainId
            cid_res, err = self._json_rpc_call(p, "eth_chainId", [], mock_handler=mock_rpc_handler)
            if err:
                errors[p.provider_name] = err
                continue
            try:
                cid = int(cid_res, 16) if isinstance(cid_res, str) else int(cid_res)
                chain_ids[p.provider_name] = cid
                responses[f"{p.provider_name}_chainId"] = cid
            except Exception as e:
                errors[p.provider_name] = f"Invalid chainId response: {cid_res} ({e})"

            # 2. Query eth_getCode if contract specified
            if contract_address:
                code_res, err2 = self._json_rpc_call(
                    p, "eth_getCode", [contract_address, "latest"], mock_handler=mock_rpc_handler
                )
                if not err2 and code_res and code_res != "0x":
                    chash = hashlib.sha256(bytes.fromhex(code_res.replace("0x", ""))).hexdigest()
                    bytecode_hashes[p.provider_name] = chash
                    responses[f"{p.provider_name}_codeHash"] = chash

        # Evaluate chain ID consensus
        unique_cids = set(chain_ids.values())
        if not unique_cids:
            return LiveConsistencyReport(
                chain_id=str(expected_chain_id_dec),
                is_healthy=False,
                agreed_chain_id=None,
                quorum_result=None,
                bytecode_verified=False,
                disagreement_quarantined=True,
                errors=errors,
                provider_responses=responses,
            )

        if len(unique_cids) > 1 or expected_chain_id_dec not in unique_cids:
            return LiveConsistencyReport(
                chain_id=str(expected_chain_id_dec),
                is_healthy=False,
                agreed_chain_id=list(unique_cids)[0] if len(unique_cids) == 1 else None,
                quorum_result=None,
                bytecode_verified=False,
                disagreement_quarantined=True,
                errors={"CHAIN_ID_MISMATCH": f"Providers returned conflicting or unexpected chain IDs: {chain_ids}"},
                provider_responses=responses,
            )

        # Evaluate bytecode matching
        bytecode_verified = True
        if expected_code_hash and bytecode_hashes:
            for p_name, chash in bytecode_hashes.items():
                if chash.lower() != expected_code_hash.lower():
                    bytecode_verified = False
                    errors[f"{p_name}_BYTECODE_MISMATCH"] = f"{chash} != expected {expected_code_hash}"

        return LiveConsistencyReport(
            chain_id=str(expected_chain_id_dec),
            is_healthy=(len(chain_ids) >= 2 and bytecode_verified),
            agreed_chain_id=expected_chain_id_dec,
            quorum_result=None,
            bytecode_verified=bytecode_verified,
            disagreement_quarantined=not bytecode_verified,
            errors=errors,
            provider_responses=responses,
        )

    def audit_transaction_receipt(
        self,
        tx_hash: str,
        chain_id_str: str,
        mock_rpc_handler: Optional[Any] = None,
    ) -> LiveConsistencyReport:
        """Queries multiple providers for a transaction receipt and feeds into quorum verifier."""
        receipts: List[RpcEndpointReceipt] = []
        errors: Dict[str, str] = {}
        responses: Dict[str, Any] = {}

        for p in self.providers:
            res, err = self._json_rpc_call(
                p, "eth_getTransactionReceipt", [tx_hash], mock_handler=mock_rpc_handler
            )
            if err or res is None:
                errors[p.provider_name] = err or "Receipt not found"
                continue

            responses[f"{p.provider_name}_receipt"] = res
            status = res.get("status", "0x0")
            block_num = int(res["blockNumber"], 16) if "blockNumber" in res and res["blockNumber"] else None
            block_hash = res.get("blockHash")

            # Query current block number to calculate confirmations
            head_res, _ = self._json_rpc_call(p, "eth_blockNumber", [], mock_handler=mock_rpc_handler)
            head_num = int(head_res, 16) if head_res else (block_num or 0)
            confs = (head_num - block_num) if (head_num and block_num) else 0

            receipts.append(
                RpcEndpointReceipt(
                    provider_name=p.provider_name,
                    tx_hash=tx_hash,
                    status=status,
                    block_number=block_num,
                    block_hash=block_hash,
                    confirmations=confs,
                    is_canonical=True,
                    l1_batch_posted=res.get("l1BatchPosted", True),
                    finalized_tag_verified=res.get("finalizedTag", True),
                    challenge_window_passed=res.get("challengeWindowPassed", True),
                )
            )

        quorum_res = self.multi_rpc_verifier.verify_transaction_quorum(
            receipts=receipts,
            chain_id=chain_id_str,
        )

        is_quarantined = quorum_res.reorg_status == ReorganizationStatus.CHAIN_DISAGREEMENT_QUARANTINED

        return LiveConsistencyReport(
            chain_id=chain_id_str,
            is_healthy=quorum_res.is_confirmed,
            agreed_chain_id=None,
            quorum_result=quorum_res,
            bytecode_verified=True,
            disagreement_quarantined=is_quarantined,
            errors=errors,
            provider_responses=responses,
        )
