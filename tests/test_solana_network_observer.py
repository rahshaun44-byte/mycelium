"""Tests for QuantumFlex Solana Network Observer Adapter."""

from __future__ import annotations

import pytest
from unittest.mock import MagicMock

from src.solana_network_observer import (
    SOLANA_GENESIS_HASHES,
    SOLANA_USDC_MINTS,
    SolanaNetworkObserver,
)


def test_solana_observer_mocked_methods():
    observer = SolanaNetworkObserver(rpc_url="https://api.devnet.solana.com", cluster="devnet")

    # Mock RPC responses
    def mock_rpc(method, params=None):
        if method == "getVersion":
            return {"solana-core": "2.0.0", "feature-set": 12345}
        elif method == "getGenesisHash":
            return SOLANA_GENESIS_HASHES["devnet"]
        elif method == "getSlot":
            return 500000000
        elif method == "getAccountInfo":
            return {
                "value": {
                    "data": {
                        "parsed": {
                            "type": "mint",
                            "info": {
                                "decimals": 6,
                                "mintAuthority": "TestAuth123",
                                "supply": "1000000000000",
                            },
                        }
                    }
                }
            }
        raise ValueError(f"Unexpected method: {method}")

    observer._rpc_call = MagicMock(side_effect=mock_rpc)

    cluster_status = observer.get_cluster_status()
    assert cluster_status.cluster == "devnet"
    assert cluster_status.genesis_verified is True
    assert cluster_status.latest_finalized_slot == 500000000
    assert cluster_status.solana_core_version == "2.0.0"

    usdc_status = observer.get_usdc_mint_status()
    assert usdc_status.cluster == "devnet"
    assert usdc_status.decimals == 6
    assert usdc_status.is_valid_usdc_mint is True
    assert usdc_status.supply_raw == 1000000000000
    assert usdc_status.supply_formatted == 1000000.0


@pytest.mark.network
def test_solana_observer_live_devnet():
    """Live integration test against Solana Devnet."""
    observer = SolanaNetworkObserver(rpc_url="https://api.devnet.solana.com", cluster="devnet")

    try:
        cluster = observer.get_cluster_status()
        assert cluster.genesis_verified is True
        assert cluster.latest_finalized_slot > 0
        assert cluster.genesis_hash == SOLANA_GENESIS_HASHES["devnet"]

        mint = observer.get_usdc_mint_status()
        assert mint.decimals == 6
        assert mint.is_valid_usdc_mint is True
        assert mint.supply_raw > 0
    except ConnectionError:
        pytest.skip("Solana devnet RPC temporarily unavailable")
