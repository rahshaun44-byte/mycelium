#!/usr/bin/env python3
"""Standalone Stripe Live Webhook Ingress Server for QuantumFlex Experiment 001.

Security Isolation Invariants:
1. Exposes ONLY:
   - POST /api/v1/stripe/webhook
   - GET /health
2. Binds strictly to loopback interface (127.0.0.1:8000 by default).
3. Completely isolates the Cloudflare Tunnel from internal admin, query,
   or settlement endpoints.
4. Reads STRIPE_WEBHOOK_SECRET from environment or flags.
5. All settlement dispatch is completely disabled ($0 payout cap).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse

# Ensure repository root is on path
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from api_node.stripe_live_webhook import (
    StripeLiveWebhookIngress,
    create_stripe_webhook_router,
)
from src.commercial_engine import CommercialEngine
from src.empirical_financial_observer import EmpiricalFinancialObserver
from src.financial_loss_observer import FinancialLossObserver
from src.production_payment_controller import (
    OperatingStage,
    ProductionPaymentController,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("quantumflex.ingress_server")


def create_isolated_ingress_app(
    db_dir: Path,
    webhook_secret: str,
    enforce_https: bool = True,
) -> FastAPI:
    """Builds a minimal, secure FastAPI app with ONLY the webhook endpoint."""
    app = FastAPI(
        title="QuantumFlex Stripe Webhook Ingress",
        version="1.0.0",
        docs_url=None,       # Disable Swagger docs in production
        redoc_url=None,      # Disable ReDoc in production
        openapi_url=None,    # Disable OpenAPI schema in production
    )

    webhook_db = db_dir / "stripe_live_webhook.db"
    obs_db = db_dir / "empirical_observer.db"
    loss_db = db_dir / "financial_loss.db"
    comm_db = db_dir / "commercial_ledger.db"

    observer = EmpiricalFinancialObserver(obs_db)
    loss_observer = FinancialLossObserver(loss_db)
    controller = ProductionPaymentController(current_stage=OperatingStage.STAGE_1_READ_ONLY)
    commercial_engine = CommercialEngine(comm_db)

    ingress = StripeLiveWebhookIngress(
        db_path=webhook_db,
        observer=observer,
        loss_observer=loss_observer,
        controller=controller,
        commercial_engine=commercial_engine,
        webhook_secret=webhook_secret,
        enforce_https=enforce_https,
    )

    # Health check for tunnel monitoring
    @app.get("/health")
    async def health():
        return JSONResponse({"status": "OK", "service": "quantumflex-stripe-ingress"})

    # Webhook endpoint router
    app.include_router(create_stripe_webhook_router(ingress))

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="QuantumFlex Stripe Ingress Daemon")
    parser.add_argument("--host", default="127.0.0.1", help="Loopback host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Local port (default: 8000)")
    parser.add_argument("--db-dir", type=Path, default=REPO_ROOT, help="Directory for SQLite WAL databases")
    parser.add_argument(
        "--no-enforce-https",
        action="store_true",
        help="Disable HTTPS requirement for local loopback testing",
    )
    args = parser.parse_args()

    webhook_secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
    if not webhook_secret:
        logger.warning(
            "STRIPE_WEBHOOK_SECRET environment variable is unset. "
            "Webhook signature verification will fail until secret is set."
        )

    logger.info("Starting QuantumFlex Isolated Webhook Ingress on %s:%d", args.host, args.port)
    logger.info("Security Gate: Ingress is isolated. Zero administrative endpoints exposed.")

    app = create_isolated_ingress_app(
        db_dir=args.db_dir,
        webhook_secret=webhook_secret,
        enforce_https=not args.no_enforce_https,
    )

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
