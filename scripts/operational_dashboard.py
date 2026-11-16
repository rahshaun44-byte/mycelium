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
from typing import Any, Dict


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


def main() -> None:
    parser = argparse.ArgumentParser(description="QuantumFlex Real-Time Financial Dashboard")
    parser.add_argument("--observer-db", type=Path, default=Path("empirical_observer.db"))
    parser.add_argument("--loss-db", type=Path, default=Path("financial_loss.db"))
    parser.add_argument("--env", type=str, default=None, help="Filter by environment (e.g. STRIPE_LIVE, SIMULATED)")
    args = parser.parse_args()

    data = generate_operational_dashboard(args.observer_db, args.loss_db, environment=args.env)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
