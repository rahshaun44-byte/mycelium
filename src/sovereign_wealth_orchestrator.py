#!/usr/bin/env python3
"""
src/sovereign_wealth_orchestrator.py
====================================
QuantumFlex Sovereign Wealth & Capital Allocation Orchestrator (QF-CAPITAL-01 / QF-AUTH-01).

Provides a strictly local, constitution-gated financial intelligence engine:
  1. Exact integer-cent 4-way Capital Allocation Waterfall:
       Gross Inflow -> Tax Reserve -> Bucket 1 (Iron Reserve, R >= 6O)
                    -> Bucket 2 (Cash-Flow Engine) & Bucket 3 (Asymmetric Research)
  2. Live OPA evaluation against `sentinel/policies/operating_constitution.rego`
     (`QF-CAPITAL-01`), with an exact fail-closed deterministic mirror when offline.
  3. Expected-Value-per-Hour (EV/h) Opportunity Ranker with hard compliance filters:
       - Rejects custodial / third-party money transmission (FinCEN FIN-2019-G001 MSB risk)
       - Rejects paid entry fees above `max_entry_fee_usd` (default $0.00)
       - Rejects cloud-spend dependencies ($0.00 cloud invariant, QF-PRIVACY-01)
       - Rejects unverified credential claims (zero certifications rule)
  4. Read-only reconciliation snapshot across `stripe_live_webhook.db` (strictly separating
     STRIPE_LIVE from STRIPE_TEST) and `revenue_mission_500k.db`.

Constitutional Invariants:
  - AUTONOMOUS_WITHDRAWALS = DISABLED
  - LIVE_SETTLEMENT = LOCKED ($0.00 autonomous dispatch)
  - Every allocation or spend draft requires explicit human sign-off (QF-AUTH-01).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STRIPE_DB = REPO_ROOT / "stripe_live_webhook.db"
DEFAULT_REVENUE_DB = REPO_ROOT / "revenue_mission_500k.db"
DEFAULT_OPA_URL = os.environ.get("OPA_ENDPOINT", "http://127.0.0.1:8181")

VALID_FUNDING_BUCKETS = frozenset({
    "IRON_RESERVE",
    "CASH_FLOW_ENGINE",
    "ASYMMETRIC_RESEARCH",
    "CLIENT_DEPOSIT",
    "NONE",
})


def usd_to_cents(amount_usd: float) -> int:
    """Convert USD float to exact integer cents (fail-closed on negative/NaN)."""
    if amount_usd != amount_usd or amount_usd < 0:
        raise ValueError(f"USD amount must be a non-negative finite number, got {amount_usd!r}")
    return int(round(amount_usd * 100))


def cents_to_usd(cents: int) -> float:
    return round(cents / 100.0, 2)


# ------------------------------------------------------------------------------
# 1. QF-CAPITAL-01 Policy Evaluation (Live OPA + Deterministic Fail-Closed Mirror)
# ------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class CapitalGateVerdict:
    allow: bool
    decision: str
    policy_source: str  # "opa_live" | "local_deterministic_mirror"
    six_month_floor_usd: float
    post_allocation_reserves_usd: float
    owner_signoff_required: bool
    autonomous_dispatch_allowed: bool
    reason: str


def _evaluate_capital_01_local(
    reserves_usd: float,
    monthly_obligations_usd: float,
    allocation_amount_usd: float = 0.0,
    funding_bucket: str = "CASH_FLOW_ENGINE",
    financial_shock: bool = False,
    discretionary_expansion: bool = False,
) -> CapitalGateVerdict:
    """Exact deterministic mirror of QF-CAPITAL-01 in sentinel/policies/operating_constitution.rego."""
    valid = (
        isinstance(reserves_usd, (int, float))
        and isinstance(monthly_obligations_usd, (int, float))
        and isinstance(allocation_amount_usd, (int, float))
        and isinstance(financial_shock, bool)
        and isinstance(discretionary_expansion, bool)
        and reserves_usd >= 0
        and monthly_obligations_usd > 0
        and allocation_amount_usd >= 0
        and funding_bucket in VALID_FUNDING_BUCKETS
    )
    if not valid:
        return CapitalGateVerdict(
            allow=False,
            decision="INVALID_CAPITAL_INPUTS",
            policy_source="local_deterministic_mirror",
            six_month_floor_usd=-1.0,
            post_allocation_reserves_usd=-1.0,
            owner_signoff_required=True,
            autonomous_dispatch_allowed=False,
            reason="Capital inputs failed validation (fail-closed).",
        )

    floor = round(6.0 * monthly_obligations_usd, 2)
    post = round(reserves_usd - allocation_amount_usd, 2)
    iron_violated = funding_bucket == "IRON_RESERVE" and (
        allocation_amount_usd > 0 or discretionary_expansion
    )

    if financial_shock:
        return CapitalGateVerdict(
            False, "FREEZE_DISCRETIONARY_SPENDING", "local_deterministic_mirror",
            floor, post, True, False, "Financial shock active: freeze discretionary spending.",
        )
    if iron_violated:
        return CapitalGateVerdict(
            False, "IRON_RESERVE_SACRED_LOCK", "local_deterministic_mirror",
            floor, post, True, False, "Bucket 1 (IRON_RESERVE) is locked against allocation or expansion.",
        )
    if reserves_usd < floor:
        return CapitalGateVerdict(
            False, "PROTECT_AND_REBUILD_RESERVES", "local_deterministic_mirror",
            floor, post, True, False,
            f"Reserves (${reserves_usd:,.2f}) are below the 6-month floor (${floor:,.2f}). Rebuild Bucket 1 first.",
        )
    if reserves_usd == floor:
        allow = allocation_amount_usd == 0 and not discretionary_expansion
        return CapitalGateVerdict(
            allow, "MAINTAIN_RESERVE_RESTRICT_EXPANSION", "local_deterministic_mirror",
            floor, post, True, False,
            "Reserves exactly equal 6-month floor: steady zero-outflow operation only.",
        )
    if post < floor:
        return CapitalGateVerdict(
            False, "POST_ALLOCATION_RESERVE_BREACH", "local_deterministic_mirror",
            floor, post, True, False,
            f"Proposed allocation (${allocation_amount_usd:,.2f}) would drop reserves to ${post:,.2f} (< ${floor:,.2f}).",
        )
    return CapitalGateVerdict(
        True, "EVALUATE_FUNDED_OPPORTUNITY", "local_deterministic_mirror",
        floor, post, True, False,
        f"Cleared by QF-CAPITAL-01 (post-allocation reserves ${post:,.2f} >= 6-month floor ${floor:,.2f}). Owner sign-off still required (QF-AUTH-01).",
    )


def evaluate_spend_request(
    reserves_usd: float,
    monthly_obligations_usd: float,
    allocation_amount_usd: float = 0.0,
    funding_bucket: str = "CASH_FLOW_ENGINE",
    financial_shock: bool = False,
    discretionary_expansion: bool = False,
    use_live_opa: bool = True,
    opa_url: str = DEFAULT_OPA_URL,
) -> CapitalGateVerdict:
    """Evaluate a capital spend/allocation request against QF-CAPITAL-01 (live OPA when available)."""
    local_verdict = _evaluate_capital_01_local(
        reserves_usd=reserves_usd,
        monthly_obligations_usd=monthly_obligations_usd,
        allocation_amount_usd=allocation_amount_usd,
        funding_bucket=funding_bucket,
        financial_shock=financial_shock,
        discretionary_expansion=discretionary_expansion,
    )
    if not use_live_opa:
        return local_verdict

    payload = {
        "input": {
            "capital": {
                "reserves": reserves_usd,
                "monthly_obligations": monthly_obligations_usd,
                "allocation_amount": allocation_amount_usd,
                "funding_bucket": funding_bucket,
                "financial_shock": financial_shock,
                "discretionary_expansion": discretionary_expansion,
            }
        }
    }
    try:
        req = urllib.request.Request(
            f"{opa_url.rstrip('/')}/v1/data/quantumflex/constitution",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        result = body.get("result")
        if isinstance(result, dict) and "qf_capital_01_allow" in result and "capital_decision" in result:
            opa_allow = bool(result["qf_capital_01_allow"])
            opa_decision = str(result["capital_decision"])
            # Fail-closed intersection: require both live OPA and deterministic check to agree on allow.
            final_allow = opa_allow and local_verdict.allow
            return CapitalGateVerdict(
                allow=final_allow,
                decision=opa_decision,
                policy_source="opa_live",
                six_month_floor_usd=local_verdict.six_month_floor_usd,
                post_allocation_reserves_usd=local_verdict.post_allocation_reserves_usd,
                owner_signoff_required=True,
                autonomous_dispatch_allowed=False,
                reason=local_verdict.reason,
            )
    except Exception:
        pass
    return local_verdict


# ------------------------------------------------------------------------------
# 2. Exact Integer-Cent 4-Way Sovereign Capital Waterfall
# ------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class CapitalAllocationDraft:
    draft_id: str
    created_at_utc: str
    gross_inflow_cents: int
    tax_reserve_cents: int
    bucket1_iron_reserve_cents: int
    bucket2_cash_flow_cents: int
    bucket3_asymmetric_cents: int
    reserves_before_cents: int
    reserves_after_cents: int
    six_month_floor_cents: int
    reserve_coverage_months_after: float
    tax_rate: float
    owner_signoff_required: bool
    autonomous_dispatch_allowed: bool
    capital_gate: CapitalGateVerdict
    draft_sha256: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "draft_id": self.draft_id,
            "created_at_utc": self.created_at_utc,
            "gross_inflow_usd": cents_to_usd(self.gross_inflow_cents),
            "tax_reserve_usd": cents_to_usd(self.tax_reserve_cents),
            "bucket1_iron_reserve_usd": cents_to_usd(self.bucket1_iron_reserve_cents),
            "bucket2_cash_flow_usd": cents_to_usd(self.bucket2_cash_flow_cents),
            "bucket3_asymmetric_usd": cents_to_usd(self.bucket3_asymmetric_cents),
            "reserves_before_usd": cents_to_usd(self.reserves_before_cents),
            "reserves_after_usd": cents_to_usd(self.reserves_after_cents),
            "six_month_floor_usd": cents_to_usd(self.six_month_floor_cents),
            "reserve_coverage_months_after": self.reserve_coverage_months_after,
            "tax_rate": self.tax_rate,
            "owner_signoff_required": self.owner_signoff_required,
            "autonomous_dispatch_allowed": self.autonomous_dispatch_allowed,
            "capital_gate": dataclasses.asdict(self.capital_gate),
            "draft_sha256": self.draft_sha256,
        }


def compute_capital_waterfall(
    gross_inflow_usd: float,
    current_reserves_usd: float,
    monthly_obligations_usd: float,
    tax_rate: float = 0.28,
    bucket2_share: float = 0.60,
    bucket3_share: float = 0.40,
    use_live_opa: bool = True,
) -> CapitalAllocationDraft:
    """Split verified gross inflow across Tax Reserve + 3 Sovereign Capital Buckets with exact cent conservation.

    Priority order (constitutionally fixed under QF-CAPITAL-01):
      1. Tax Reserve (`gross * tax_rate`) — quarantined first.
      2. Bucket 1 (`IRON_RESERVE`) — absorbs 100% of post-tax net until `reserves >= 6 * monthly_obligations`.
      3. Bucket 2 (`CASH_FLOW_ENGINE`) & Bucket 3 (`ASYMMETRIC_RESEARCH`) — receive remaining surplus
         only after the 6-month Iron Reserve floor is fully satisfied.
    """
    if not (0.0 <= tax_rate <= 0.50):
        raise ValueError(f"tax_rate must be between 0.0 and 0.50, got {tax_rate}")
    if monthly_obligations_usd <= 0:
        raise ValueError("monthly_obligations_usd must be > 0")
    if abs((bucket2_share + bucket3_share) - 1.0) > 1e-6 or bucket2_share < 0 or bucket3_share < 0:
        raise ValueError("bucket2_share and bucket3_share must be non-negative and sum to 1.0")

    gross_c = usd_to_cents(gross_inflow_usd)
    reserves_c = usd_to_cents(current_reserves_usd)
    obligations_c = usd_to_cents(monthly_obligations_usd)
    floor_c = 6 * obligations_c

    tax_c = int(round(gross_c * tax_rate))
    net_c = gross_c - tax_c

    shortfall_c = max(0, floor_c - reserves_c)
    b1_c = min(net_c, shortfall_c)
    surplus_c = net_c - b1_c

    b2_c = int(round(surplus_c * bucket2_share))
    b3_c = surplus_c - b2_c  # exact cent conservation

    assert tax_c + b1_c + b2_c + b3_c == gross_c, "Capital conservation invariant violated"

    reserves_after_c = reserves_c + b1_c
    coverage_months = round(reserves_after_c / obligations_c, 2)

    gate = evaluate_spend_request(
        reserves_usd=cents_to_usd(reserves_after_c),
        monthly_obligations_usd=cents_to_usd(obligations_c),
        allocation_amount_usd=0.0,
        funding_bucket="CASH_FLOW_ENGINE",
        use_live_opa=use_live_opa,
    )

    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    canonical_body = {
        "created_at_utc": ts,
        "gross_inflow_cents": gross_c,
        "tax_reserve_cents": tax_c,
        "bucket1_iron_reserve_cents": b1_c,
        "bucket2_cash_flow_cents": b2_c,
        "bucket3_asymmetric_cents": b3_c,
        "reserves_before_cents": reserves_c,
        "reserves_after_cents": reserves_after_c,
        "six_month_floor_cents": floor_c,
        "tax_rate": tax_rate,
    }
    digest = hashlib.sha256(json.dumps(canonical_body, sort_keys=True).encode("utf-8")).hexdigest()
    draft_id = f"QF-ALLOC-{digest[:12].upper()}"

    return CapitalAllocationDraft(
        draft_id=draft_id,
        created_at_utc=ts,
        gross_inflow_cents=gross_c,
        tax_reserve_cents=tax_c,
        bucket1_iron_reserve_cents=b1_c,
        bucket2_cash_flow_cents=b2_c,
        bucket3_asymmetric_cents=b3_c,
        reserves_before_cents=reserves_c,
        reserves_after_cents=reserves_after_c,
        six_month_floor_cents=floor_c,
        reserve_coverage_months_after=coverage_months,
        tax_rate=tax_rate,
        owner_signoff_required=True,
        autonomous_dispatch_allowed=False,
        capital_gate=gate,
        draft_sha256=digest,
    )


# ------------------------------------------------------------------------------
# 3. Compliance-Gated Expected-Value Opportunity Ranker (EV / hour)
# ------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class WealthOpportunity:
    opportunity_id: str
    title: str
    stream: str  # "pqc_sprint" | "security_bounty" | "engineering_contract" | "marketplace_receipts" | "grant"
    gross_payout_usd: float
    win_probability: float  # 0.0 - 1.0
    estimated_hours: float
    entry_fee_usd: float = 0.0
    custodial: bool = False
    transmits_third_party_funds: bool = False
    requires_cloud_spend: bool = False
    requires_unverified_credentials: bool = False
    notes: str = ""

    def expected_value_usd(self) -> float:
        net_win = max(0.0, self.gross_payout_usd - self.entry_fee_usd)
        return round((self.win_probability * net_win) - ((1.0 - self.win_probability) * self.entry_fee_usd), 2)

    def ev_per_hour_usd(self) -> float:
        if self.estimated_hours <= 0:
            return 0.0
        return round(self.expected_value_usd() / self.estimated_hours, 2)


def default_sovereign_opportunities() -> List[WealthOpportunity]:
    """Curated baseline opportunities grounded in docs/MONETIZATION_ASSESSMENT_2026-10-20.md."""
    return [
        WealthOpportunity(
            opportunity_id="OPP-PQC-SPRINT",
            title="Fixed-Price PQC Readiness & CBOM Sprint (OMB M-26-15 / CNSA 2.0)",
            stream="pqc_sprint",
            gross_payout_usd=2_000.0,
            win_probability=0.25,
            estimated_hours=15.0,
            notes="Uses existing CBOM + OPA membrane_health.rego stack; zero cloud spend, zero custody.",
        ),
        WealthOpportunity(
            opportunity_id="OPP-CONTRACT-CPP-PQC",
            title="Freelance C++20 / OpenSSL 3.5 ML-KEM / mTLS Integration Contract",
            stream="engineering_contract",
            gross_payout_usd=2_500.0,
            win_probability=0.30,
            estimated_hours=35.0,
            notes="Direct skill monetization; zero certifications claimed, portfolio-backed.",
        ),
        WealthOpportunity(
            opportunity_id="OPP-MLDSA-BUGHUNT",
            title="ML-DSA / ML-KEM Open-Source Library Differential Bug Hunt (KAT + Fuzz)",
            stream="security_bounty",
            gross_payout_usd=5_000.0,
            win_probability=0.12,
            estimated_hours=25.0,
            notes="Strictly local offline differential fuzzing; zero entry fee, public bounty scope.",
        ),
        WealthOpportunity(
            opportunity_id="OPP-IMMUNEFI-ZERO-FEE",
            title="Zero-Fee DeFi Invariant Audit (Foundry + Halmos Local-Only)",
            stream="security_bounty",
            gross_payout_usd=10_000.0,
            win_probability=0.06,
            estimated_hours=30.0,
            notes="Strictly local under QF-SEC-POLICY-001; zero entry fee, high leverage on fresh upgrades.",
        ),
        WealthOpportunity(
            opportunity_id="OPP-MARKETPLACE-RECEIPTS",
            title="Post-Quantum Signed Agent Audit Receipts (Marketplace-Billed Actor)",
            stream="marketplace_receipts",
            gross_payout_usd=600.0,
            win_probability=0.35,
            estimated_hours=18.0,
            notes="Marketplace handles billing (no FinCEN MSB custody risk); hybrid Ed25519 + ML-DSA-65.",
        ),
    ]


def rank_opportunities(
    opportunities: List[WealthOpportunity],
    max_entry_fee_usd: float = 0.0,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Filter opportunities through legal/constitutional gates and rank eligible ones by EV/hour."""
    eligible: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []

    for opp in opportunities:
        reasons: List[str] = []
        if opp.custodial or opp.transmits_third_party_funds:
            reasons.append("FinCEN MSB risk (FIN-2019-G001): custodial or third-party fund transmission blocked")
        if opp.entry_fee_usd > max_entry_fee_usd:
            reasons.append(f"entry fee ${opp.entry_fee_usd:.2f} exceeds owner cap ${max_entry_fee_usd:.2f}")
        if opp.requires_cloud_spend:
            reasons.append("violates QF-PRIVACY-01 ($0.00 cloud spend invariant)")
        if opp.requires_unverified_credentials:
            reasons.append("violates owner credential rule (no unverified certifications)")
        if opp.estimated_hours <= 0 or not (0.0 <= opp.win_probability <= 1.0):
            reasons.append("invalid hours or win_probability")

        row = {
            "opportunity_id": opp.opportunity_id,
            "title": opp.title,
            "stream": opp.stream,
            "gross_payout_usd": opp.gross_payout_usd,
            "win_probability": opp.win_probability,
            "estimated_hours": opp.estimated_hours,
            "entry_fee_usd": opp.entry_fee_usd,
            "expected_value_usd": opp.expected_value_usd(),
            "ev_per_hour_usd": opp.ev_per_hour_usd(),
            "notes": opp.notes,
        }
        if reasons:
            row["rejection_reasons"] = reasons
            rejected.append(row)
        else:
            eligible.append(row)

    eligible.sort(key=lambda r: (r["ev_per_hour_usd"], r["expected_value_usd"]), reverse=True)
    return eligible, rejected


# ------------------------------------------------------------------------------
# 4. Read-Only Local Financial Snapshot (Stripe Live vs Test + Revenue Ledger)
# ------------------------------------------------------------------------------
def inspect_local_wealth_snapshot(
    stripe_db: Path = DEFAULT_STRIPE_DB,
    revenue_db: Path = DEFAULT_REVENUE_DB,
) -> Dict[str, Any]:
    """Read-only audit of local financial databases, strictly separating STRIPE_LIVE from STRIPE_TEST."""
    stripe_summary: Dict[str, Any] = {
        "db_present": stripe_db.exists(),
        "live_succeeded_count": 0,
        "live_succeeded_usd": 0.0,
        "test_events_count": 0,
        "test_events_usd": 0.0,
        "other_events_count": 0,
    }
    if stripe_db.exists():
        con = sqlite3.connect(f"file:{stripe_db}?mode=ro", uri=True)
        try:
            rows = con.execute(
                "SELECT livemode, payment_status, amount_cents, event_type FROM stripe_webhook_events"
            ).fetchall()
            for livemode, pay_status, amount_cents, event_type in rows:
                amt = int(amount_cents or 0)
                if int(livemode or 0) == 1 and pay_status == "succeeded" and event_type in (
                    "payment_intent.succeeded",
                    "charge.succeeded",
                ):
                    stripe_summary["live_succeeded_count"] += 1
                    stripe_summary["live_succeeded_usd"] = round(
                        stripe_summary["live_succeeded_usd"] + cents_to_usd(amt), 2
                    )
                elif int(livemode or 0) == 0:
                    stripe_summary["test_events_count"] += 1
                    stripe_summary["test_events_usd"] = round(
                        stripe_summary["test_events_usd"] + cents_to_usd(amt), 2
                    )
                else:
                    stripe_summary["other_events_count"] += 1
        finally:
            con.close()

    revenue_summary: Dict[str, Any] = {
        "db_present": revenue_db.exists(),
        "customers": 0,
        "invoices": 0,
        "verified_transactions": 0,
        "operating_expenses": 0,
    }
    if revenue_db.exists():
        con = sqlite3.connect(f"file:{revenue_db}?mode=ro", uri=True)
        try:
            for key, table in (
                ("customers", "revenue_customers"),
                ("invoices", "revenue_invoices"),
                ("verified_transactions", "verified_transactions"),
                ("operating_expenses", "operating_expenses"),
            ):
                try:
                    revenue_summary[key] = int(con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
                except sqlite3.OperationalError:
                    revenue_summary[key] = 0
        finally:
            con.close()

    snapshot = {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "operating_stage": "STAGE_1_READ_ONLY",
        "autonomous_withdrawals": "DISABLED",
        "live_settlement": "LOCKED",
        "stripe_ingress": stripe_summary,
        "revenue_ledger": revenue_summary,
        "realized_live_revenue_usd": stripe_summary["live_succeeded_usd"],
    }
    snapshot["snapshot_sha256"] = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return snapshot
