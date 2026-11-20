"""QuantumFlex Subscription Checkout Session Builder.

Part of Phase 2: Commercialization & Revenue Generation.
Generates authenticated Stripe Checkout Sessions (or simulated checkout sessions in test)
for the three monetization tiers:
- STARTER: $29/mo (Basic Monitoring, Daily Health Reports)
- PROFESSIONAL: $99/mo (Multi-RPC Anti-Collusion, Payment Reconcile, Ingress Alerts)
- ENTERPRISE: $299/mo (Solana Observer, Core API Access, Custom Webhooks, Priority Quorum)

Provides:
1. CLI tool: python3 scripts/commercial_checkout.py --plan PROFESSIONAL --customer-email user@example.com
2. API Helper: create_checkout_session(plan, email, success_url, cancel_url)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import httpx
from src.commercial_engine import (
    PLAN_MONTHLY_PRICES_CENTS,
    CommercialEngine,
    CustomerRecord,
    SubscriptionPlan,
)


def create_stripe_checkout_session(
    plan: SubscriptionPlan,
    customer_email: str,
    success_url: str = "https://quantumflex.io/dashboard?session_id={CHECKOUT_SESSION_ID}",
    cancel_url: str = "https://quantumflex.io/pricing",
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Creates a Stripe Checkout Session via official Stripe REST API or deterministic mock if key unset."""
    secret_key = api_key or os.environ.get("STRIPE_SECRET_KEY", "")
    unit_amount = PLAN_MONTHLY_PRICES_CENTS[plan]
    plan_name = f"QuantumFlex {plan.value.capitalize()} Tier"

    if secret_key:
        headers = {
            "Authorization": f"Bearer {secret_key}",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {
            "mode": "subscription",
            "payment_method_types[0]": "card",
            "customer_email": customer_email,
            "success_url": success_url,
            "cancel_url": cancel_url,
            "line_items[0][price_data][currency]": "usd",
            "line_items[0][price_data][product_data][name]": plan_name,
            "line_items[0][price_data][unit_amount]": str(unit_amount),
            "line_items[0][price_data][recurring][interval]": "month",
            "line_items[0][quantity]": "1",
            "metadata[plan]": plan.value,
        }
        resp = httpx.post("https://api.stripe.com/v1/checkout/sessions", headers=headers, data=data, timeout=10.0)
        resp.raise_for_status()
        session_data = resp.json()
        return {
            "mode": "LIVE_STRIPE",
            "session_id": session_data.get("id"),
            "url": session_data.get("url"),
            "plan": plan.value,
            "amount_usd": unit_amount / 100.0,
            "customer_email": customer_email,
        }
    else:
        # Offline / Pre-Stripe API Key deterministic simulation
        mock_id = f"cs_qf_{plan.value.lower()}_{int(time.time())}"
        return {
            "mode": "SIMULATED_CHECKOUT",
            "session_id": mock_id,
            "url": f"https://checkout.stripe.com/pay/{mock_id}#mock",
            "plan": plan.value,
            "amount_usd": unit_amount / 100.0,
            "customer_email": customer_email,
            "note": "Set STRIPE_SECRET_KEY to generate live Stripe hosted checkout sessions.",
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="QuantumFlex Commercial Checkout Session Generator")
    parser.add_argument(
        "--plan",
        choices=["STARTER", "PROFESSIONAL", "ENTERPRISE"],
        default="PROFESSIONAL",
        help="Subscription Plan (default: PROFESSIONAL)",
    )
    parser.add_argument("--customer-email", required=True, help="Customer billing email")
    parser.add_argument("--success-url", default="https://quantumflex.io/dashboard?session_id={CHECKOUT_SESSION_ID}")
    parser.add_argument("--cancel-url", default="https://quantumflex.io/pricing")
    args = parser.parse_args()

    plan_enum = SubscriptionPlan(args.plan)
    session = create_stripe_checkout_session(
        plan=plan_enum,
        customer_email=args.customer_email,
        success_url=args.success_url,
        cancel_url=args.cancel_url,
    )
    print(json.dumps(session, indent=2))


if __name__ == "__main__":
    main()
