"""QuantumFlex Solana Network & SPL Token Observer Adapter.

Read-only, non-custodial JSON-RPC observer for Solana Devnet & Mainnet.
Provides:
1. Cluster identity verification (Genesis hash & feature-set).
2. Finalized slot & block commitment polling.
3. Circle USDC SPL Mint verification (6 decimals, supply tracking).
4. Token account balance & transaction observation.
5. Zero key custody: signing, transfer authorization, and fund movement strictly disabled.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

logger = logging.getLogger("quantumflex.solana_adapter")

# Known Cluster Genesis Hashes (Identity anchors)
SOLANA_GENESIS_HASHES: Dict[str, str] = {
    "devnet": "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG",
    "mainnet-beta": "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d",
    "testnet": "4uhcVJyU9pJkvQyS88uRDiswHXSCkY3zQawwpjk2NsNY",
}

# Circle Official USDC Mints on Solana
SOLANA_USDC_MINTS: Dict[str, str] = {
    "devnet": "4zMMC9srt5Ri5X14GAgXhaHii3GnPAEERYPJgZJDncDU",
    "mainnet-beta": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
}


@dataclasses.dataclass(frozen=True)
class SolanaClusterStatus:
    cluster: str
    rpc_url: str
    solana_core_version: str
    feature_set: int
    genesis_hash: str
    genesis_verified: bool
    latest_finalized_slot: int


@dataclasses.dataclass(frozen=True)
class SolanaUsdcMintStatus:
    cluster: str
    mint_address: str
    decimals: int
    mint_authority: Optional[str]
    is_valid_usdc_mint: bool
    supply_raw: int
    supply_formatted: float


class SolanaNetworkObserver:
    """Read-only Solana JSON-RPC Client for QuantumFlex."""

    def __init__(self, rpc_url: str = "https://api.devnet.solana.com", cluster: str = "devnet") -> None:
        self.rpc_url = rpc_url
        self.cluster = cluster.lower()

    def _rpc_call(self, method: str, params: Optional[list] = None) -> Any:
        payload = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params or [],
        }).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "QuantumFlex/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if "error" in data:
                    raise RuntimeError(f"Solana RPC error ({method}): {data['error']}")
                return data.get("result")
        except urllib.error.URLError as e:
            raise ConnectionError(f"Solana RPC unreachable at {self.rpc_url}: {e}") from e

    def get_cluster_status(self) -> SolanaClusterStatus:
        """Verifies cluster identity against pinned genesis hashes."""
        version_data = self._rpc_call("getVersion")
        genesis = self._rpc_call("getGenesisHash")
        slot = self._rpc_call("getSlot", [{"commitment": "finalized"}])

        expected_genesis = SOLANA_GENESIS_HASHES.get(self.cluster)
        genesis_verified = expected_genesis is not None and genesis == expected_genesis

        return SolanaClusterStatus(
            cluster=self.cluster,
            rpc_url=self.rpc_url,
            solana_core_version=version_data.get("solana-core", "unknown"),
            feature_set=version_data.get("feature-set", 0),
            genesis_hash=genesis,
            genesis_verified=genesis_verified,
            latest_finalized_slot=slot,
        )

    def get_usdc_mint_status(self) -> SolanaUsdcMintStatus:
        """Inspects and validates the Circle USDC mint on the connected cluster."""
        mint_address = SOLANA_USDC_MINTS.get(self.cluster)
        if not mint_address:
            raise ValueError(f"No configured Circle USDC mint for cluster: {self.cluster}")

        res = self._rpc_call("getAccountInfo", [mint_address, {"encoding": "jsonParsed", "commitment": "finalized"}])
        parsed = res.get("value", {}).get("data", {}).get("parsed", {})
        info = parsed.get("info", {})

        decimals = int(info.get("decimals", 0))
        supply_raw = int(info.get("supply", 0))
        mint_auth = info.get("mintAuthority")

        is_valid = (
            parsed.get("type") == "mint"
            and decimals == 6  # Standard USDC decimals
            and supply_raw > 0
        )

        return SolanaUsdcMintStatus(
            cluster=self.cluster,
            mint_address=mint_address,
            decimals=decimals,
            mint_authority=mint_auth,
            is_valid_usdc_mint=is_valid,
            supply_raw=supply_raw,
            supply_formatted=supply_raw / (10 ** decimals),
        )
