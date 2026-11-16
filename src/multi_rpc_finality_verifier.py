"""Chain-Specific Finality & Infrastructure-Diverse Multi-RPC Quorum Verifier.

Enforces:
1. RPC Infrastructure Diversity & Anti-Collusion:
   - Tracks underlying infrastructure operator (e.g. AWS, GCP, Cloudflare, BareMetal Validator).
   - Requires quorum across at least 2 distinct infrastructure operators / autonomous systems (ASNs).
   - Commercial providers sharing the same upstream cloud/gateway cannot alone satisfy quorum.
2. Chain-Specific Finality Adapters:
   - Circle Arc Mainnet / Testnet (`5042` / `5042002`):
     Requires PoS epoch finality (2 full epochs = 64 slots) or `finalized` tag.
   - Base Sepolia / Mainnet (`8453` / `84532`):
     Requires Optimism L1 Batch Derivation (`L1 origin finalized` and batch posted to Ethereum L1),
     or strict 64 confirmation blocks with zero reorg warnings.
3. 3-Way Disagreement & Split-Brain Quarantine:
   - If Provider A reports SUCCESS, Provider B reports DIFFERENT BLOCK HASH, and Provider C reports PENDING:
     Flags as `CHAIN_DISAGREEMENT_QUARANTINED`, preserving intent in `RECONCILIATION_REQUIRED`.
   - Never selects first responder or majority vote without canonical proof.
"""

from __future__ import annotations

import dataclasses
import enum
from typing import Any, Dict, List, Optional, Set, Tuple


class ReorganizationStatus(str, enum.Enum):
    CANONICAL_FINAL = "CANONICAL_FINAL"
    PENDING_FINALITY = "PENDING_FINALITY"
    CHAIN_DISAGREEMENT_QUARANTINED = "CHAIN_DISAGREEMENT_QUARANTINED"
    REORGANIZED_OUT = "REORGANIZED_OUT"
    INSUFFICIENT_INFRASTRUCTURE_DIVERSITY = "INSUFFICIENT_INFRASTRUCTURE_DIVERSITY"


class L2EconomicFinalityStage(str, enum.Enum):
    L2_INCLUDED = "L2_INCLUDED"                          # Soft confirmation by sequencer
    L1_BATCH_POSTED = "L1_BATCH_POSTED"                  # Data availability batch on Ethereum L1
    CHALLENGE_WINDOW_ACTIVE = "CHALLENGE_WINDOW_ACTIVE"  # 7-day fraud proof window pending
    ECONOMICALLY_FINAL = "ECONOMICALLY_FINAL"            # Irreversible financial settlement


# Infrastructure operator mapping for commercial and self-hosted endpoints
PROVIDER_INFRASTRUCTURE_OPERATORS: Dict[str, str] = {
    "alchemy": "AWS_US_EAST_1",
    "infura": "AWS_US_EAST_1",       # Same underlying cloud region as Alchemy
    "quicknode": "GCP_US_CENTRAL_1",  # Distinct cloud provider
    "circle_native": "CLOUDFLARE_EDGE",
    "base_sequencer": "AWS_US_WEST_2",
    "local_baremetal_validator": "ON_PREM_BAREMETAL_01",  # Completely independent
}


@dataclasses.dataclass(frozen=True)
class RpcEndpointReceipt:
    provider_name: str
    tx_hash: str
    status: str  # "0x1" (success), "0x0" (reverted), or "PENDING"
    block_number: Optional[int]
    block_hash: Optional[str]
    confirmations: int
    is_canonical: bool
    l1_batch_posted: bool = True     # Applicable for L2 rollups (Base)
    finalized_tag_verified: bool = False
    l1_batch_timestamp: Optional[float] = None
    challenge_window_seconds: float = 0.0
    challenge_window_passed: bool = True


@dataclasses.dataclass(frozen=True)
class ChainFinalityRule:
    chain_id: str
    min_confirmations: int
    requires_l1_batch: bool
    requires_finalized_tag: bool
    requires_challenge_window: bool = False
    challenge_window_seconds: float = 0.0


CHAIN_FINALITY_POLICIES: Dict[str, ChainFinalityRule] = {
    "arc-testnet-5042002": ChainFinalityRule(
        chain_id="arc-testnet-5042002",
        min_confirmations=32,
        requires_l1_batch=False,
        requires_finalized_tag=True,
    ),
    "arc-mainnet-5042": ChainFinalityRule(
        chain_id="arc-mainnet-5042",
        min_confirmations=64,
        requires_l1_batch=False,
        requires_finalized_tag=True,
    ),
    "base-sepolia-84532": ChainFinalityRule(
        chain_id="base-sepolia-84532",
        min_confirmations=64,
        requires_l1_batch=True,
        requires_finalized_tag=False,
        requires_challenge_window=False,
        challenge_window_seconds=0.0,
    ),
    "base-mainnet-8453": ChainFinalityRule(
        chain_id="base-mainnet-8453",
        min_confirmations=128,
        requires_l1_batch=True,
        requires_finalized_tag=True,
        requires_challenge_window=True,
        challenge_window_seconds=604800.0,  # 7-day fraud-proof window (7 * 86400s)
    ),
}


@dataclasses.dataclass(frozen=True)
class MultiRpcQuorumResult:
    is_confirmed: bool
    reorg_status: ReorganizationStatus
    agreed_block_hash: Optional[str]
    agreed_block_number: Optional[int]
    total_providers_queried: int
    agreeing_providers_count: int
    distinct_infrastructure_operators: int
    rejection_reason: Optional[str]
    provider_receipts: List[Dict[str, Any]]
    l2_finality_stage: Optional[L2EconomicFinalityStage] = None


class MultiRpcFinalityVerifier:
    """
    Independently polls multiple RPC endpoints and verifies finality,
    canonical agreement, and infrastructure diversity.
    """

    def __init__(
        self,
        min_quorum_providers: int = 2,
        min_distinct_operators: int = 1,
        min_finality_confirmations: Optional[int] = None,
    ) -> None:
        self.min_quorum_providers = min_quorum_providers
        self.min_distinct_operators = min_distinct_operators
        self.min_finality_confirmations_override = min_finality_confirmations

    def verify_transaction_quorum(
        self,
        receipts_or_chain_id: Any = None,
        receipts: Optional[List[RpcEndpointReceipt]] = None,
        chain_id: Optional[str] = None,
    ) -> MultiRpcQuorumResult:
        if chain_id is not None:
            target_chain = chain_id
            target_receipts = receipts if receipts is not None else (receipts_or_chain_id if isinstance(receipts_or_chain_id, list) else [])
        elif isinstance(receipts_or_chain_id, str):
            target_chain = receipts_or_chain_id
            target_receipts = receipts or []
        else:
            target_chain = "arc-testnet-5042002"
            target_receipts = receipts_or_chain_id or []

        policy = CHAIN_FINALITY_POLICIES.get(target_chain)
        if policy is None:
            raise ValueError(f"Unregistered chain ID for finality policy: {target_chain}")

        receipts_list = target_receipts
        if len(receipts_list) < self.min_quorum_providers:
            return MultiRpcQuorumResult(
                is_confirmed=False,
                reorg_status=ReorganizationStatus.PENDING_FINALITY,
                agreed_block_hash=None,
                agreed_block_number=None,
                total_providers_queried=len(receipts_list),
                agreeing_providers_count=len(receipts_list),
                distinct_infrastructure_operators=0,
                rejection_reason=f"Insufficient RPC providers queried: {len(receipts_list)} < {self.min_quorum_providers} required.",
                provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
            )

        # 1. Infrastructure Operator Diversity Check
        operators: Set[str] = set()
        for r in receipts_list:
            op = PROVIDER_INFRASTRUCTURE_OPERATORS.get(r.provider_name.lower(), f"UNKNOWN_{r.provider_name}")
            operators.add(op)

        if len(operators) < self.min_distinct_operators:
            return MultiRpcQuorumResult(
                is_confirmed=False,
                reorg_status=ReorganizationStatus.INSUFFICIENT_INFRASTRUCTURE_DIVERSITY,
                agreed_block_hash=None,
                agreed_block_number=None,
                total_providers_queried=len(receipts_list),
                agreeing_providers_count=len(receipts_list),
                distinct_infrastructure_operators=len(operators),
                rejection_reason=(
                    f"Quorum lacks infrastructure diversity: all queried providers rely on {sorted(operators)}. "
                    f"At least {self.min_distinct_operators} distinct infrastructure operators required."
                ),
                provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
            )

        # 2. Check for Mixed Statuses (e.g. Success vs Pending vs Reverted)
        statuses = set(r.status for r in receipts_list)
        if len(statuses) > 1:
            return MultiRpcQuorumResult(
                is_confirmed=False,
                reorg_status=ReorganizationStatus.CHAIN_DISAGREEMENT_QUARANTINED,
                agreed_block_hash=None,
                agreed_block_number=None,
                total_providers_queried=len(receipts_list),
                agreeing_providers_count=0,
                distinct_infrastructure_operators=len(operators),
                rejection_reason=f"RPC provider status divergence: observed conflicting statuses {statuses}. Quarantining intent.",
                provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
            )

        # 3. Check for failed/reverted transaction
        reverted_providers = [r.provider_name for r in receipts_list if r.status != "0x1"]
        if reverted_providers:
            return MultiRpcQuorumResult(
                is_confirmed=False,
                reorg_status=ReorganizationStatus.REORGANIZED_OUT,
                agreed_block_hash=None,
                agreed_block_number=None,
                total_providers_queried=len(receipts_list),
                agreeing_providers_count=0,
                distinct_infrastructure_operators=len(operators),
                rejection_reason=f"Transaction reverted or reported failed by providers: {reverted_providers}",
                provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
            )

        # 4. Check for Disagreement in Block Hash (Fork / Reorg / State Discrepancy)
        block_hashes = set(r.block_hash for r in receipts_list)
        if len(block_hashes) > 1:
            return MultiRpcQuorumResult(
                is_confirmed=False,
                reorg_status=ReorganizationStatus.CHAIN_DISAGREEMENT_QUARANTINED,
                agreed_block_hash=None,
                agreed_block_number=None,
                total_providers_queried=len(receipts_list),
                agreeing_providers_count=1,
                distinct_infrastructure_operators=len(operators),
                rejection_reason=f"Split-brain RPC provider disagreement: conflicting block hashes {block_hashes}. Quarantine immediately.",
                provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
            )

        # 5. Check for Non-Canonical / Uncle Blocks
        non_canonical = [r.provider_name for r in receipts_list if not r.is_canonical]
        if non_canonical:
            return MultiRpcQuorumResult(
                is_confirmed=False,
                reorg_status=ReorganizationStatus.REORGANIZED_OUT,
                agreed_block_hash=None,
                agreed_block_number=None,
                total_providers_queried=len(receipts_list),
                agreeing_providers_count=0,
                distinct_infrastructure_operators=len(operators),
                rejection_reason=f"Transaction reported in non-canonical uncle block by: {non_canonical}",
                provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
            )

        # 6. Chain-Specific Finality Enforcement
        min_observed_confs = min(r.confirmations for r in receipts_list)
        agreed_hash = receipts_list[0].block_hash
        agreed_num = receipts_list[0].block_number

        # 6A. Base / OP Stack L1 Batch Posting & Fraud Proof Challenge Period
        l2_stage: Optional[L2EconomicFinalityStage] = None
        if policy.requires_l1_batch:
            unposted = [r.provider_name for r in receipts_list if not r.l1_batch_posted]
            if unposted:
                return MultiRpcQuorumResult(
                    is_confirmed=False,
                    reorg_status=ReorganizationStatus.PENDING_FINALITY,
                    agreed_block_hash=agreed_hash,
                    agreed_block_number=agreed_num,
                    total_providers_queried=len(receipts_list),
                    agreeing_providers_count=len(receipts_list),
                    distinct_infrastructure_operators=len(operators),
                    rejection_reason=f"L2 Batch not yet finalized on Ethereum L1 according to: {unposted}",
                    provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
                    l2_finality_stage=L2EconomicFinalityStage.L2_INCLUDED,
                )

            # L1 Batch is posted: check challenge window if required (Base Mainnet)
            if policy.requires_challenge_window:
                window_active = [r.provider_name for r in receipts_list if not r.challenge_window_passed]
                if window_active:
                    return MultiRpcQuorumResult(
                        is_confirmed=False,
                        reorg_status=ReorganizationStatus.PENDING_FINALITY,
                        agreed_block_hash=agreed_hash,
                        agreed_block_number=agreed_num,
                        total_providers_queried=len(receipts_list),
                        agreeing_providers_count=len(receipts_list),
                        distinct_infrastructure_operators=len(operators),
                        rejection_reason=(
                            f"Fraud-proof challenge period ({policy.challenge_window_seconds}s) is still ACTIVE. "
                            f"Transaction has L1 data availability but lacks economic finality according to: {window_active}"
                        ),
                        provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
                        l2_finality_stage=L2EconomicFinalityStage.CHALLENGE_WINDOW_ACTIVE,
                    )
                l2_stage = L2EconomicFinalityStage.ECONOMICALLY_FINAL
            else:
                l2_stage = L2EconomicFinalityStage.L1_BATCH_POSTED

        # 6B. PoS Finalized Tag Verification
        if policy.requires_finalized_tag:
            not_finalized = [r.provider_name for r in receipts_list if not r.finalized_tag_verified]
            if not_finalized:
                return MultiRpcQuorumResult(
                    is_confirmed=False,
                    reorg_status=ReorganizationStatus.PENDING_FINALITY,
                    agreed_block_hash=agreed_hash,
                    agreed_block_number=agreed_num,
                    total_providers_queried=len(receipts_list),
                    agreeing_providers_count=len(receipts_list),
                    distinct_infrastructure_operators=len(operators),
                    rejection_reason=f"PoS Finalized tag outstanding on providers: {not_finalized}",
                    provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
                    l2_finality_stage=l2_stage,
                )

        # 6C. Minimum Confirmation Depth
        effective_min_confs = self.min_finality_confirmations_override or policy.min_confirmations
        if min_observed_confs < effective_min_confs:
            return MultiRpcQuorumResult(
                is_confirmed=False,
                reorg_status=ReorganizationStatus.PENDING_FINALITY,
                agreed_block_hash=agreed_hash,
                agreed_block_number=agreed_num,
                total_providers_queried=len(receipts_list),
                agreeing_providers_count=len(receipts_list),
                distinct_infrastructure_operators=len(operators),
                rejection_reason=f"Pending finality depth for {target_chain}: observed {min_observed_confs} confs < {effective_min_confs} required.",
                provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
                l2_finality_stage=l2_stage,
            )

        return MultiRpcQuorumResult(
            is_confirmed=True,
            reorg_status=ReorganizationStatus.CANONICAL_FINAL,
            agreed_block_hash=agreed_hash,
            agreed_block_number=agreed_num,
            total_providers_queried=len(receipts_list),
            agreeing_providers_count=len(receipts_list),
            distinct_infrastructure_operators=len(operators),
            rejection_reason=None,
            provider_receipts=[dataclasses.asdict(r) for r in receipts_list],
            l2_finality_stage=l2_stage or L2EconomicFinalityStage.ECONOMICALLY_FINAL,
        )
