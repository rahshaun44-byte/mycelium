#!/usr/bin/env python3
"""
scripts/qf_wealth_cli.py
========================
QuantumFlex Sovereign Wealth & Capital Allocation CLI (QF-CAPITAL-01 / QF-AUTH-01).

Strictly local, fail-closed, zero autonomous withdrawals ($0.00 live dispatch).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.sovereign_wealth_orchestrator import (
    compute_capital_waterfall,
    default_sovereign_opportunities,
    evaluate_spend_request,
    inspect_local_wealth_snapshot,
    rank_opportunities,
)


def cmd_status(args: argparse.Namespace) -> int:
    snap = inspect_local_wealth_snapshot()
    if args.json:
        print(json.dumps(snap, indent=2))
        return 0
    s = snap["stripe_ingress"]
    r = snap["revenue_ledger"]
    print("=" * 72)
    print("  QUANTUMFLEX SOVEREIGN WEALTH SNAPSHOT (READ-ONLY)")
    print("=" * 72)
    print(f"Operating Stage        : {snap['operating_stage']}")
    print(f"Autonomous Withdrawals : {snap['autonomous_withdrawals']} | Live Settlement: {snap['live_settlement']}")
    print(f"Realized Live Revenue  : ${snap['realized_live_revenue_usd']:,.2f} USD")
    print("-" * 72)
    print(f"Stripe Ingress DB      : live={s['live_succeeded_count']} (${s['live_succeeded_usd']:,.2f}) | "
          f"test={s['test_events_count']} (${s['test_events_usd']:,.2f})")
    print(f"Revenue Mission DB     : customers={r['customers']} | invoices={r['invoices']} | "
          f"verified_tx={r['verified_transactions']} | expenses={r['operating_expenses']}")
    print(f"Snapshot SHA-256       : {snap['snapshot_sha256'][:32]}...")
    print("=" * 72)
    return 0


def cmd_waterfall(args: argparse.Namespace) -> int:
    draft = compute_capital_waterfall(
        gross_inflow_usd=args.inflow,
        current_reserves_usd=args.reserves,
        monthly_obligations_usd=args.obligations,
        tax_rate=args.tax_rate,
        bucket2_share=args.bucket2_share,
        bucket3_share=round(1.0 - args.bucket2_share, 6),
        use_live_opa=not args.offline_opa,
    )
    d = draft.to_dict()
    if args.json:
        print(json.dumps(d, indent=2))
        return 0
    print("=" * 72)
    print(f"  SOVEREIGN CAPITAL WATERFALL DRAFT — {d['draft_id']}")
    print("=" * 72)
    print(f"Gross Inflow           : ${d['gross_inflow_usd']:>10,.2f}")
    print(f"  1. Tax Reserve ({int(d['tax_rate']*100)}%) : ${d['tax_reserve_usd']:>10,.2f}")
    print(f"  2. Bucket 1 (Iron)   : ${d['bucket1_iron_reserve_usd']:>10,.2f}  (floor: ${d['six_month_floor_usd']:,.2f})")
    print(f"  3. Bucket 2 (CashFl) : ${d['bucket2_cash_flow_usd']:>10,.2f}")
    print(f"  4. Bucket 3 (Asym)   : ${d['bucket3_asymmetric_usd']:>10,.2f}")
    print("-" * 72)
    print(f"Reserves After         : ${d['reserves_after_usd']:,.2f} ({d['reserve_coverage_months_after']} months)")
    print(f"QF-CAPITAL-01 Verdict  : {d['capital_gate']['decision']} (allow={d['capital_gate']['allow']}, source={d['capital_gate']['policy_source']})")
    print(f"Owner Sign-Off Req.    : {d['owner_signoff_required']} (Autonomous dispatch: {d['autonomous_dispatch_allowed']})")
    print(f"Draft SHA-256          : {d['draft_sha256'][:32]}...")
    print("=" * 72)
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    verdict = evaluate_spend_request(
        reserves_usd=args.reserves,
        monthly_obligations_usd=args.obligations,
        allocation_amount_usd=args.spend,
        funding_bucket=args.bucket,
        financial_shock=args.shock,
        discretionary_expansion=args.expansion,
        use_live_opa=not args.offline_opa,
    )
    if args.json:
        print(json.dumps(verdict.__dict__, indent=2))
        return 0 if verdict.allow else 2
    print("=" * 72)
    print("  QF-CAPITAL-01 SPEND GATE EVALUATION")
    print("=" * 72)
    print(f"Allow                  : {verdict.allow}")
    print(f"Decision               : {verdict.decision}")
    print(f"Policy Source          : {verdict.policy_source}")
    print(f"6-Month Floor (6O)     : ${verdict.six_month_floor_usd:,.2f}")
    print(f"Post-Allocation Res.   : ${verdict.post_allocation_reserves_usd:,.2f}")
    print(f"Owner Sign-Off Req.    : {verdict.owner_signoff_required}")
    print(f"Reason                 : {verdict.reason}")
    print("=" * 72)
    return 0 if verdict.allow else 2


def cmd_rank(args: argparse.Namespace) -> int:
    eligible, rejected = rank_opportunities(
        default_sovereign_opportunities(),
        max_entry_fee_usd=args.max_entry_fee,
    )
    if args.json:
        print(json.dumps({"eligible": eligible, "rejected": rejected}, indent=2))
        return 0
    print("=" * 72)
    print(f"  SOVEREIGN OPPORTUNITY RANKER (max_entry_fee=${args.max_entry_fee:.2f})")
    print("=" * 72)
    for idx, opp in enumerate(eligible, start=1):
        print(f"  #{idx} [{opp['opportunity_id']}] {opp['title']}")
        print(f"      EV/hr: ${opp['ev_per_hour_usd']:,.2f}/h | EV: ${opp['expected_value_usd']:,.2f} | "
              f"P={int(opp['win_probability']*100)}% x ${opp['gross_payout_usd']:,.0f} / {opp['estimated_hours']}h")
    if rejected:
        print("-" * 72)
        print("Rejected by compliance gates:")
        for r in rejected:
            print(f"  [DENY] {r['opportunity_id']}: {'; '.join(r['rejection_reasons'])}")
    print("=" * 72)
    return 0


def cmd_sync_athena(args: argparse.Namespace) -> int:
    from ai_training.training_pipeline.privacy_scrubber import scrub_text
    from sentinel.intelligence.athena_vector_db import AthenaVectorStore

    eligible, _ = rank_opportunities(default_sovereign_opportunities(), max_entry_fee_usd=0.0)
    lines = [
        "# QuantumFlex Sovereign Wealth & Capital Allocation Playbook (QF-CAPITAL-01 / QF-AUTH-01)",
        "",
        "## Constitutional Capital Waterfall",
        "- Operating Stage: STAGE_1_READ_ONLY (autonomous withdrawals DISABLED, live settlement LOCKED).",
        "- Every incoming verified dollar splits with exact integer-cent conservation:",
        "  1. Tax Reserve (default 28%) quarantined immediately.",
        "  2. Bucket 1 (IRON_RESERVE): absorbs 100% of post-tax net until liquid reserves R >= 6 * O (six months of obligations). Sacred lock forbids spending or expansion from Bucket 1.",
        "  3. Bucket 2 (CASH_FLOW_ENGINE, 60% of surplus) and Bucket 3 (ASYMMETRIC_RESEARCH, 40% of surplus) receive funding only after R >= 6O is satisfied.",
        "- Hard Legal Filters: zero custodial/third-party fund transmission (FinCEN FIN-2019-G001 MSB risk), $0.00 default entry fee cap, $0.00 cloud spend (QF-PRIVACY-01), zero unverified credentials.",
        "",
        "## Ranked Zero-Fee, Zero-Cloud Revenue Streams (by EV/hour)",
    ]
    for idx, opp in enumerate(eligible, start=1):
        lines.append(
            f"- #{idx} {opp['opportunity_id']} — {opp['title']}: "
            f"EV/hr=${opp['ev_per_hour_usd']:.2f}, EV=${opp['expected_value_usd']:.2f} "
            f"(P={int(opp['win_probability']*100)}% of ${opp['gross_payout_usd']:.0f} over {opp['estimated_hours']}h). {opp['notes']}"
        )

    scrubbed, _ = scrub_text("\n".join(lines))
    source_key = "wealth_strategy:sovereign_wealth_orchestrator"
    store = AthenaVectorStore()
    store.delete_by_source(source_key)
    ok = store.add_document(
        content=scrubbed,
        source=source_key,
        metadata={
            "category": "sovereign_wealth",
            "evidence_tier": "verified",
            "access_role": "sovereign_internal",
            "policy": "QF-CAPITAL-01",
        },
    )
    if not ok:
        print("[ERROR] Failed to embed wealth playbook into Athena.", file=sys.stderr)
        return 1
    store.invalidate_cache()
    print(f"Synced privacy-scrubbed Sovereign Wealth Playbook into Athena ({source_key}). Total vectors: {store.count()}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="QuantumFlex Sovereign Wealth CLI (QF-CAPITAL-01 / QF-AUTH-01)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_stat = sub.add_parser("status", help="Read-only audit of local Stripe ingress and revenue ledger")
    p_stat.add_argument("--json", action="store_true")

    p_wf = sub.add_parser("waterfall", help="Compute exact 4-way sovereign capital allocation draft")
    p_wf.add_argument("--inflow", type=float, required=True, help="Gross incoming USD amount")
    p_wf.add_argument("--reserves", type=float, required=True, help="Current verified liquid reserves (USD)")
    p_wf.add_argument("--obligations", type=float, required=True, help="Monthly household + operating obligations (USD)")
    p_wf.add_argument("--tax-rate", type=float, default=0.28)
    p_wf.add_argument("--bucket2-share", type=float, default=0.60)
    p_wf.add_argument("--offline-opa", action="store_true")
    p_wf.add_argument("--json", action="store_true")

    p_gate = sub.add_parser("gate", help="Evaluate a spend request against QF-CAPITAL-01")
    p_gate.add_argument("--reserves", type=float, required=True)
    p_gate.add_argument("--obligations", type=float, required=True)
    p_gate.add_argument("--spend", type=float, required=True)
    p_gate.add_argument("--bucket", default="CASH_FLOW_ENGINE")
    p_gate.add_argument("--shock", action="store_true")
    p_gate.add_argument("--expansion", action="store_true")
    p_gate.add_argument("--offline-opa", action="store_true")
    p_gate.add_argument("--json", action="store_true")

    p_rank = sub.add_parser("rank", help="Rank compliant zero-cloud wealth opportunities by EV/hour")
    p_rank.add_argument("--max-entry-fee", type=float, default=0.0)
    p_rank.add_argument("--json", action="store_true")

    sub.add_parser("sync-athena", help="Scrub and index the Sovereign Wealth Playbook into Athena vector memory")

    args = parser.parse_args()
    dispatch = {
        "status": cmd_status,
        "waterfall": cmd_waterfall,
        "gate": cmd_gate,
        "rank": cmd_rank,
        "sync-athena": cmd_sync_athena,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
