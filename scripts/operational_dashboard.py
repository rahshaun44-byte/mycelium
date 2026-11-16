#!/usr/bin/env python3
"""QuantumFlex Operational Financial & Telemetry Dashboard.

Part of QuantumFlex v1.1 Deliverable 6:
Aggregates and formats real-time financial health, payment flows, on-chain settlements,
observed network gas fees, infrastructure incidents, and financial loss accounting.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def generate_operational_dashboard(
    observer_db_path: Path,
    loss_register_db_path: Path,
    environment: Optional[str] = None,
) -> Dict[str, Any]:
    """Compiles dashboard telemetry into a structured status report."""
    dashboard = {
        "status": "OPERATIONAL",
        "filter_environment": environment,
        "payments": {},
        "settlements": {},
        "infrastructure": {},
        "financial_losses": {},
    }

    if observer_db_path.exists():
        conn = sqlite3.connect(str(observer_db_path))
        try:
            cur = conn.cursor()
            if environment:
                cur.execute(
                    "SELECT COUNT(*), COALESCE(SUM(amount_micro_usdc), 0), COALESCE(SUM(duplicate_count), 0) "
                    "FROM empirical_payment_observations WHERE environment = ?",
                    (environment,),
                )
            else:
                cur.execute(
                    "SELECT COUNT(*), COALESCE(SUM(amount_micro_usdc), 0), COALESCE(SUM(duplicate_count), 0) "
                    "FROM empirical_payment_observations"
                )
            p_count, p_vol, p_dups = cur.fetchone()
            dashboard["payments"] = {
                "total_count": p_count,
                "total_volume_micro_usdc": p_vol,
                "total_volume_usd": p_vol / 1_000_000.0,
                "duplicate_webhooks_absorbed": p_dups,
            }

            if environment:
                cur.execute(
                    "SELECT COUNT(*), COALESCE(SUM(gas_fee_micro_usdc), 0), COALESCE(AVG(finality_latency_ms), 0) "
                    "FROM empirical_settlement_observations WHERE finality_timestamp IS NOT NULL AND environment = ?",
                    (environment,),
                )
            else:
                cur.execute(
                    "SELECT COUNT(*), COALESCE(SUM(gas_fee_micro_usdc), 0), COALESCE(AVG(finality_latency_ms), 0) "
                    "FROM empirical_settlement_observations WHERE finality_timestamp IS NOT NULL"
                )
            s_count, s_fees, avg_latency = cur.fetchone()
            dashboard["settlements"] = {
                "finalized_count": s_count,
                "total_network_fees_micro_usdc": s_fees,
                "avg_finality_latency_ms": avg_latency,
            }

            if environment:
                cur.execute(
                    "SELECT severity, COUNT(*) FROM empirical_infrastructure_incidents WHERE environment = ? GROUP BY severity",
                    (environment,),
                )
            else:
                cur.execute("SELECT severity, COUNT(*) FROM empirical_infrastructure_incidents GROUP BY severity")
            dashboard["infrastructure"]["incidents_by_severity"] = dict(cur.fetchall())

            # Environment partition breakdown
            cur.execute(
                "SELECT environment, COUNT(*), COALESCE(SUM(amount_micro_usdc), 0) FROM empirical_payment_observations GROUP BY environment"
            )
            dashboard["payments"]["by_environment"] = {
                r[0]: {"count": r[1], "volume_micro_usdc": r[2]} for r in cur.fetchall()
            }
        finally:
            conn.close()

    if loss_register_db_path.exists():
        conn = sqlite3.connect(str(loss_register_db_path))
        try:
            cur = conn.cursor()
            cur.execute("SELECT classification, SUM(impact_micro_usdc), COUNT(*) FROM financial_loss_register GROUP BY classification")
            rows = cur.fetchall()
            loss_summary = {
                "total_confirmed_loss_micro_usdc": 0,
                "total_excess_fees_micro_usdc": 0,
                "total_liquidity_locked_micro_usdc": 0,
                "by_classification": {},
            }
            for cls_name, total_impact, count in rows:
                total_impact = total_impact or 0
                loss_summary["by_classification"][cls_name] = {"count": count, "impact_micro_usdc": total_impact}
                if cls_name == "CONFIRMED_LOSS":
                    loss_summary["total_confirmed_loss_micro_usdc"] += total_impact
                elif cls_name == "EXCESS_NETWORK_FEE":
                    loss_summary["total_excess_fees_micro_usdc"] += total_impact
                elif cls_name == "TEMPORARY_LIQUIDITY_LOCKUP":
                    loss_summary["total_liquidity_locked_micro_usdc"] += total_impact

            dashboard["financial_losses"] = loss_summary
        finally:
            conn.close()

    return dashboard


def format_infrastructure_console(report: Dict[str, Any]) -> str:
    lines = [
        "============================================================",
        "               QUANTUMFLEX FOUNDATION v1.0                  ",
        "              INFRASTRUCTURE CONTROL CENTER                 ",
        "============================================================",
        f"Timestamp (UTC): {report.get('timestamp_utc')}",
        f"Operating Stage: {report.get('operating_stage')}",
        "------------------------------------------------------------",
    ]
    infra = report.get("infrastructure", {})
    order = [
        ("CORE API", "core_api"),
        ("STRIPE", "stripe"),
        ("CIRCLE", "circle"),
        ("CIRCLE ARC", "circle_arc"),
        ("BASE", "base"),
        ("ALCHEMY", "alchemy"),
        ("MULTI-RPC", "multi_rpc"),
        ("SOLANA", "solana"),
        ("FOUNDRY", "foundry"),
        ("CIRCLECI", "circleci"),
        ("IVE", "ive"),
        ("ATHENA", "athena"),
        ("AMARA", "amara"),
    ]
    for label, key in order:
        entry = infra.get(key, {})
        status = entry.get("status", "UNKNOWN")
        lines.append(f"{label:<26} {status}")

    lines.extend([
        "------------------------------------------------------------",
        f"BLOCKCHAIN SETTLEMENT      {report.get('blockchain_settlement_dispatch')}",
        f"AUTOMATED PAYOUTS          CAP: ${report.get('settlement_payout_ceiling_usdc', 0):.2f}",
        f"LIVE PAYMENT OBSERVATION   {report.get('live_payment_observation')}",
        "============================================================",
    ])
def format_commercial_console(summary: Any) -> str:
    lines = [
        "============================================================",
        " QUANTUMFLEX COMMERCIAL & REVENUE CENTER",
        "============================================================",
        f"TOTAL COLLECTED REVENUE (GROSS)   ${summary.total_collected_revenue_usd:>10.2f}",
        f"MONTHLY RECURRING REVENUE (MRR)   ${summary.mrr_usd:>10.2f}",
        f"ANNUAL RECURRING REVENUE  (ARR)   ${summary.arr_usd:>10.2f}",
        "------------------------------------------------------------",
        f"TOTAL REGISTERED CUSTOMERS        {summary.total_customers:>10}",
        f"ACTIVE RECURRING SUBSCRIPTIONS    {summary.active_subscriptions:>10}",
        f"CANCELLED SUBSCRIPTIONS           {summary.cancelled_subscriptions:>10}",
        f"PAST DUE SUBSCRIPTIONS            {summary.past_due_subscriptions:>10}",
        "------------------------------------------------------------",
        f"SUCCESSFUL INVOICE PAYMENTS       {summary.successful_payments_count:>10}",
        f"FAILED INVOICE PAYMENTS           {summary.failed_payments_count:>10}",
        "============================================================",
        "PLAN TIERS:",
        "  • STARTER:      $29.00/mo (Basic Monitoring, Daily Health)",
        "  • PROFESSIONAL: $99.00/mo (Multi-RPC Quorum, Reconcile, Webhooks)",
        "  • ENTERPRISE:  $299.00/mo (Solana Observer, Core API, Quorum)",
        "============================================================",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="QuantumFlex Real-Time Financial & Infrastructure Dashboard")
    parser.add_argument("--observer-db", type=Path, default=Path("empirical_observer.db"))
    parser.add_argument("--loss-db", type=Path, default=Path("financial_loss.db"))
    parser.add_argument("--commercial-db", type=Path, default=Path("commercial_ledger.db"))
    parser.add_argument("--env", type=str, default=None, help="Filter by environment (e.g. STRIPE_LIVE, SIMULATED)")
    parser.add_argument("--infra", action="store_true", help="Print unified infrastructure control center status")
    parser.add_argument("--commercial", action="store_true", help="Print commercial subscription and revenue status")
    args = parser.parse_args()

    if args.infra:
        from src.infrastructure_status import get_unified_infrastructure_report
        report = get_unified_infrastructure_report()
        print(format_infrastructure_console(report))
        return

    if args.commercial:
        from src.commercial_engine import CommercialEngine
        comm_engine = CommercialEngine(args.commercial_db)
        summary = comm_engine.get_revenue_summary()
        print(format_commercial_console(summary))
        return

    data = generate_operational_dashboard(args.observer_db, args.loss_db, environment=args.env)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
