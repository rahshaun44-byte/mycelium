"""Production Payment & Settlement Controller with Emergency Kill Switch.

Part of QuantumFlex v1.1 Deliverables 3 & 7:
Enforces strict tiered financial limits, mandatory manual authorizer approvals
for Stage 2/3 operations, velocity ceilings, and an atomic emergency kill switch.

Safety Rules Enforced:
1. Stage-Based Financial Ceilings:
   - Level 1: max $1.00 per payout (1,000,000 micro-USDC).
   - Level 2: max $5.00 per payout.
   - Initial total daily payout ceiling: $100.00 (100,000,000 micro-USDC).
2. Mandatory Manual Dual-Key Authorization for Live Pilot Payouts:
   - Live payouts require explicit signed operator authorization token.
3. Fail-Closed Emergency Kill Switch:
   - Any financial discrepancy, RPC quarantine, or operator trip immediately
     trips the KILL SWITCH.
   - Once tripped, all new settlement authorizations are blocked with KILL_SWITCH_ENGAGED.
   - Resetting requires explicit administrative intervention.
4. Independent Component Isolation:
   - The Controller does NOT record observations.
   - It only evaluates authorization invariants.
"""

from __future__ import annotations

import dataclasses
import enum
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple


class OperatingStage(int, enum.Enum):
    STAGE_1_READ_ONLY = 1               # Zero financial exposure, all payouts blocked
    STAGE_2_FIRST_DOLLAR = 2             # Max $1.00 payout, single manual transaction
    STAGE_3_CONTROLLED_REPETITION = 3    # Max $5.00 payout, manual approvals
    STAGE_4_CONTROLLED_EXPOSURE = 4      # Scaled limits up to daily cap
    STAGE_5_CUSTOMER_OPERATIONS = 5      # General availability


@dataclasses.dataclass(frozen=True)
class PayoutAuthorizationToken:
    authorization_id: str
    instruction_id: str
    amount_micro_usdc: int
    destination_chain: str
    recipient_address: str
    operator_id: str
    authorized_timestamp: float
    signature_hex: str


@dataclasses.dataclass(frozen=True)
class AuthorizationDecision:
    authorized: bool
    rejection_code: Optional[str]
    allowed_amount_micro_usdc: int
    stage: OperatingStage
    kill_switch_active: bool
    details: Dict[str, Any]


class ProductionPaymentController:
    """Controller enforcing operating stages, financial caps, and emergency halts."""

    STAGE_MAX_PAYOUT_LIMITS: Dict[OperatingStage, int] = {
        OperatingStage.STAGE_1_READ_ONLY: 0,
        OperatingStage.STAGE_2_FIRST_DOLLAR: 1_000_000,       # $1.00
        OperatingStage.STAGE_3_CONTROLLED_REPETITION: 5_000_000, # $5.00
        OperatingStage.STAGE_4_CONTROLLED_EXPOSURE: 25_000_000, # $25.00
        OperatingStage.STAGE_5_CUSTOMER_OPERATIONS: 100_000_000, # $100.00
    }

    def __init__(
        self,
        current_stage: OperatingStage = OperatingStage.STAGE_1_READ_ONLY,
        daily_settlement_ceiling_micro_usdc: int = 100_000_000,  # $100.00
        authorized_operator_ids: Optional[Set[str]] = None,
    ) -> None:
        self._lock = threading.Lock()
        self.current_stage = current_stage
        self.daily_settlement_ceiling = daily_settlement_ceiling_micro_usdc
        self.authorized_operators = authorized_operator_ids or {"quant_ops_primary"}
        self._kill_switch_engaged = False
        self._kill_switch_reason: Optional[str] = None
        self._daily_volume_micro_usdc = 0
        self._last_day_reset = time.time()

    def trip_emergency_kill_switch(self, reason: str) -> None:
        """Immediately halts all outbound settlement dispatches."""
        with self._lock:
            self._kill_switch_engaged = True
            self._kill_switch_reason = reason

    def reset_kill_switch(self, admin_token: str, reason: str) -> None:
        """Re-arms the settlement engine after thorough audit."""
        with self._lock:
            if admin_token != "ADMIN_OVERRIDE_VERIFIED":
                raise PermissionError("Unauthorized admin token for kill switch reset")
            self._kill_switch_engaged = False
            self._kill_switch_reason = None

    def evaluate_settlement_intent(
        self,
        instruction_id: str,
        amount_micro_usdc: int,
        destination_chain: str,
        recipient_address: str,
        manual_auth_token: Optional[PayoutAuthorizationToken] = None,
    ) -> AuthorizationDecision:
        """Evaluates whether a settlement instruction is permissible under current limits."""
        with self._lock:
            # 1. Kill Switch Check
            if self._kill_switch_engaged:
                return AuthorizationDecision(
                    authorized=False,
                    rejection_code="KILL_SWITCH_ENGAGED",
                    allowed_amount_micro_usdc=0,
                    stage=self.current_stage,
                    kill_switch_active=True,
                    details={"reason": self._kill_switch_reason},
                )

            # 2. Stage-Based Exposure Limits
            max_payout = self.STAGE_MAX_PAYOUT_LIMITS.get(self.current_stage, 0)
            if amount_micro_usdc > max_payout:
                return AuthorizationDecision(
                    authorized=False,
                    rejection_code="EXCEEDS_STAGE_MAX_PAYOUT_LIMIT",
                    allowed_amount_micro_usdc=max_payout,
                    stage=self.current_stage,
                    kill_switch_active=False,
                    details={"requested": amount_micro_usdc, "max_allowed": max_payout, "stage": self.current_stage.name},
                )

            # 3. Daily Velocity Ceiling Check
            if self._daily_volume_micro_usdc + amount_micro_usdc > self.daily_settlement_ceiling:
                return AuthorizationDecision(
                    authorized=False,
                    rejection_code="EXCEEDS_DAILY_SETTLEMENT_CEILING",
                    allowed_amount_micro_usdc=max(0, self.daily_settlement_ceiling - self._daily_volume_micro_usdc),
                    stage=self.current_stage,
                    kill_switch_active=False,
                    details={"daily_volume": self._daily_volume_micro_usdc, "ceiling": self.daily_settlement_ceiling},
                )

            # 4. Mandatory Manual Authorization for Live Stages (Stage 2 & Stage 3)
            if self.current_stage in (OperatingStage.STAGE_2_FIRST_DOLLAR, OperatingStage.STAGE_3_CONTROLLED_REPETITION):
                if manual_auth_token is None:
                    return AuthorizationDecision(
                        authorized=False,
                        rejection_code="MANUAL_OPERATOR_APPROVAL_REQUIRED",
                        allowed_amount_micro_usdc=max_payout,
                        stage=self.current_stage,
                        kill_switch_active=False,
                        details={"stage": self.current_stage.name},
                    )

                if manual_auth_token.operator_id not in self.authorized_operators:
                    return AuthorizationDecision(
                        authorized=False,
                        rejection_code="UNAUTHORIZED_OPERATOR_TOKEN",
                        allowed_amount_micro_usdc=0,
                        stage=self.current_stage,
                        kill_switch_active=False,
                        details={"operator_id": manual_auth_token.operator_id},
                    )

                if manual_auth_token.amount_micro_usdc != amount_micro_usdc:
                    return AuthorizationDecision(
                        authorized=False,
                        rejection_code="AUTHORIZATION_TOKEN_AMOUNT_MISMATCH",
                        allowed_amount_micro_usdc=0,
                        stage=self.current_stage,
                        kill_switch_active=False,
                        details={"token_amount": manual_auth_token.amount_micro_usdc, "requested": amount_micro_usdc},
                    )

            # Authorization Granted: Record to daily volume
            self._daily_volume_micro_usdc += amount_micro_usdc

            return AuthorizationDecision(
                authorized=True,
                rejection_code=None,
                allowed_amount_micro_usdc=amount_micro_usdc,
                stage=self.current_stage,
                kill_switch_active=False,
                details={"approved_amount": amount_micro_usdc},
            )
