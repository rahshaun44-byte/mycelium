"""QuantumFlex Stripe Catalog Inspector & Provisioner.

Safely inspects the connected Stripe account:
- Reads API key strictly from local protected file (.stripe_api_key) or environment.
- NEVER outputs or prints the secret key.
- Determines whether the account is in testmode or livemode.
- Retrieves existing recurring products and prices.
- If products don't exist yet, provisions QuantumFlex Starter ($29/mo) and Professional ($99/mo).
- Outputs only sanitized non-sensitive metadata (Product IDs, Price IDs, Mode, Currency).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import httpx


def load_stripe_api_key(key_path: Optional[Path] = None) -> str:
    """Loads Stripe secret key strictly without logging or exposing."""
    env_key = os.environ.get("STRIPE_SECRET_KEY", "").strip()
    if env_key:
        return env_key
    target = key_path or (REPO_ROOT / ".stripe_api_key")
    if target.is_file():
        key = target.read_text().strip()
        if key:
            return key
    return ""


def inspect_stripe_account(api_key: str) -> Dict[str, Any]:
    """Inspects Stripe account mode and retrieves existing products and prices."""
    if not api_key:
        return {
            "status": "MISSING_KEY",
            "message": "No secret key found in STRIPE_SECRET_KEY or .stripe_api_key",
        }

    mode = "TEST_MODE" if api_key.startswith("sk_test_") else ("LIVE_MODE" if api_key.startswith("sk_live_") else "CUSTOM_KEY")
    key_prefix = api_key[:7] + "..." if len(api_key) > 10 else "***"

    headers = {
        "Authorization": f"Bearer {api_key}",
    }

    # 1. Fetch account / balance info to verify key validity
    try:
        acc_resp = httpx.get("https://api.stripe.com/v1/balance", headers=headers, timeout=10.0)
        acc_resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        return {
            "status": "AUTHENTICATION_FAILED",
            "mode": mode,
            "http_status": e.response.status_code,
            "error": e.response.json().get("error", {}).get("message", str(e)),
        }
    except Exception as e:
        return {
            "status": "CONNECTION_ERROR",
            "mode": mode,
            "error": str(e),
        }

    # 2. Fetch active products
    prod_resp = httpx.get("https://api.stripe.com/v1/products?active=true&limit=20", headers=headers, timeout=10.0)
    prod_resp.raise_for_status()
    products_raw = prod_resp.json().get("data", [])

    # 3. Fetch active recurring prices
    price_resp = httpx.get("https://api.stripe.com/v1/prices?active=true&type=recurring&limit=20", headers=headers, timeout=10.0)
    price_resp.raise_for_status()
    prices_raw = price_resp.json().get("data", [])

    products = []
    for p in products_raw:
        pid = p.get("id")
        p_prices = [
            {
                "price_id": pr.get("id"),
                "currency": pr.get("currency"),
                "unit_amount_cents": pr.get("unit_amount"),
                "unit_amount_usd": (pr.get("unit_amount") or 0) / 100.0,
                "interval": pr.get("recurring", {}).get("interval"),
            }
            for pr in prices_raw
            if pr.get("product") == pid
        ]
        products.append({
            "product_id": pid,
            "name": p.get("name"),
            "description": p.get("description"),
            "prices": p_prices,
        })

    return {
        "status": "AUTHENTICATED",
        "account_mode": mode,
        "key_prefix": key_prefix,
        "total_products_found": len(products),
        "products": products,
    }


def provision_default_catalog(api_key: str) -> Dict[str, Any]:
    """Creates QuantumFlex Starter ($29/mo) and Professional ($99/mo) if not already existing."""
    current = inspect_stripe_account(api_key)
    if current.status != "AUTHENTICATED":
        return current

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/x-www-form-urlencoded",
    }

    results = {}
    catalog_spec = [
        {
            "name": "QuantumFlex Starter",
            "description": "Basic monitoring dashboard, daily health reports, durable payment ingress.",
            "amount_cents": 2900,
            "interval": "month",
        },
        {
            "name": "QuantumFlex Professional",
            "description": "Multi-RPC anti-collusion quorum, payment reconciliation, webhook ingress alerts.",
            "amount_cents": 9900,
            "interval": "month",
        },
    ]

    for item in catalog_spec:
        # Check if already present by name
        existing = [p for p in current.get("products", []) if p.get("name") == item["name"]]
        if existing and existing[0].get("prices"):
            results[item["name"]] = {
                "status": "ALREADY_EXISTS",
                "product_id": existing[0]["product_id"],
                "price_id": existing[0]["prices"][0]["price_id"],
                "amount_usd": existing[0]["prices"][0]["unit_amount_usd"],
            }
            continue

        # 1. Create product
        prod_data = {
            "name": item["name"],
            "description": item["description"],
        }
        p_res = httpx.post("https://api.stripe.com/v1/products", headers=headers, data=prod_data, timeout=10.0)
        p_res.raise_for_status()
        p_obj = p_res.json()
        pid = p_obj["id"]

        # 2. Create recurring price
        price_data = {
            "product": pid,
            "currency": "usd",
            "unit_amount": str(item["amount_cents"]),
            "recurring[interval]": item["interval"],
        }
        pr_res = httpx.post("https://api.stripe.com/v1/prices", headers=headers, data=price_data, timeout=10.0)
        pr_res.raise_for_status()
        pr_obj = pr_res.json()
        price_id = pr_obj["id"]

        results[item["name"]] = {
            "status": "CREATED",
            "product_id": pid,
            "price_id": price_id,
            "amount_usd": item["amount_cents"] / 100.0,
        }

    return {
        "account_mode": current.get("account_mode"),
        "provisioning_results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="QuantumFlex Stripe Catalog Inspector")
    parser.add_argument("--provision", action="store_true", help="Provision Starter and Professional catalog items if missing")
    args = parser.parse_args()

    api_key = load_stripe_api_key()
    if not api_key:
        print(json.dumps({
            "status": "MISSING_KEY",
            "message": "File .stripe_api_key is empty or missing. Please write your Stripe Secret Key to .stripe_api_key (chmod 600)."
        }, indent=2))
        return

    if args.provision:
        res = provision_default_catalog(api_key)
    else:
        res = inspect_stripe_account(api_key)

    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
