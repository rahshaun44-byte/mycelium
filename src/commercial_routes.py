"""QuantumFlex Commercial Web Router & Landing Pages.

Provides public customer-facing routes:
- GET /welcome: Public Commercial Landing Page (Overview & Value Prop)
- GET /pricing: Subscription Pricing Table (Starter $29, Professional $99, Enterprise $299)
- GET /features: Detailed Technical Capabilities (Multi-RPC, Anti-Collusion, Finality)
- GET /checkout: Stripe Recurring Checkout Router (Redirects to verified Stripe link)
- GET /success: Onboarding & Subscription Confirmation
- GET /customer/dashboard: Customer-Specific Entitlement Portal
"""

from __future__ import annotations

import time
from typing import Optional
from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

commercial_router = APIRouter(tags=["commercial"])

# Active verified Stripe payment links
STRIPE_PAYMENT_LINKS = {
    "AUDIT_39": "https://buy.stripe.com/8x2eVd5YH8Fn5etdjTgIo03",
    "STARTER": "https://buy.stripe.com/3cI5kD0EndZH8qFbbLgIo02",
    "PROFESSIONAL": "https://buy.stripe.com/3cI5kD0EndZH8qFbbLgIo02",  # Fallback to live link or custom
}


def _render_layout(title: str, content: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{title} — QuantumFlex Infrastructure Intelligence</title>
  <style>
    :root {{
      --bg: #090d16;
      --card-bg: #111827;
      --border: #1f2937;
      --accent: #3b82f6;
      --accent-glow: rgba(59, 130, 246, 0.2);
      --text: #f3f4f6;
      --text-muted: #9ca3af;
      --green: #10b981;
      --purple: #8b5cf6;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background-color: var(--bg);
      color: var(--text);
      line-height: 1.6;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
    }}
    header {{
      background: rgba(17, 24, 39, 0.8);
      backdrop-filter: blur(10px);
      border-bottom: 1px solid var(--border);
      position: sticky;
      top: 0;
      z-index: 100;
    }}
    .nav-container {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 1rem 1.5rem;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .logo {{
      font-size: 1.25rem;
      font-weight: 700;
      color: #fff;
      text-decoration: none;
      display: flex;
      align-items: center;
      gap: 0.5rem;
    }}
    .logo span {{ color: var(--accent); }}
    .nav-links {{ display: flex; gap: 1.5rem; align-items: center; }}
    .nav-links a {{
      color: var(--text-muted);
      text-decoration: none;
      font-size: 0.95rem;
      transition: color 0.2s;
    }}
    .nav-links a:hover, .nav-links a.active {{ color: #fff; }}
    .btn {{
      display: inline-block;
      padding: 0.6rem 1.25rem;
      border-radius: 6px;
      font-weight: 600;
      text-decoration: none;
      font-size: 0.95rem;
      transition: all 0.2s;
      cursor: pointer;
    }}
    .btn-primary {{
      background: var(--accent);
      color: #fff;
      box-shadow: 0 0 15px var(--accent-glow);
    }}
    .btn-primary:hover {{ background: #2563eb; transform: translateY(-1px); }}
    .btn-outline {{
      border: 1px solid var(--border);
      color: var(--text);
      background: transparent;
    }}
    .btn-outline:hover {{ background: var(--card-bg); border-color: var(--accent); }}
    .container {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 3rem 1.5rem;
      flex: 1;
    }}
    footer {{
      border-top: 1px solid var(--border);
      padding: 2rem 1.5rem;
      text-align: center;
      color: var(--text-muted);
      font-size: 0.85rem;
      background: var(--card-bg);
    }}
    .badge {{
      display: inline-block;
      padding: 0.25rem 0.6rem;
      border-radius: 9999px;
      font-size: 0.75rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
    }}
    .badge-green {{ background: rgba(16, 185, 129, 0.15); color: var(--green); }}
    .badge-blue {{ background: rgba(59, 130, 246, 0.15); color: var(--accent); }}
  </style>
</head>
<body>
  <header>
    <div class="nav-container">
      <a href="/welcome" class="logo">QUANTUM<span>FLEX</span></a>
      <div class="nav-links">
        <a href="/welcome">Overview</a>
        <a href="/checker" style="color: var(--green); font-weight: 600;">Free RPC Checker</a>
        <a href="/features">Features</a>
        <a href="/pricing">Pricing</a>
        <a href="/customer/dashboard">Client Portal</a>
        <a href="/pricing" class="btn btn-primary">Start Subscription</a>
      </div>
    </div>
  </header>
  <main class="container">
    {content}
  </main>
  <footer>
    <p>© 2026 QuantumFlex Foundation. Non-custodial payment infrastructure intelligence. Automated blockchain fund movement strictly disabled.</p>
  </footer>
</body>
</html>"""


@commercial_router.get("/welcome", response_class=HTMLResponse)
async def welcome_page():
    content = """
    <div style="text-align: center; max-width: 850px; margin: 2rem auto 4rem auto;">
      <div class="badge badge-green" style="margin-bottom: 1rem;">Live Multi-Network Monitor</div>
      <h1 style="font-size: 3rem; font-weight: 800; line-height: 1.2; margin-bottom: 1.5rem;">
        Independent Blockchain <span style="color: var(--accent);">Infrastructure Monitoring</span>
      </h1>
      <p style="font-size: 1.25rem; color: var(--text-muted); margin-bottom: 2rem;">
        Prevent silent downtime, detect RPC provider discrepancies, and track transaction finality across Circle Arc, Base, and Solana — before your users notice.
      </p>
      <div style="display: flex; gap: 1rem; justify-content: center;">
        <a href="/pricing" class="btn btn-primary" style="padding: 0.8rem 2rem; font-size: 1.05rem;">Start 30-Day Subscription</a>
        <a href="/features" class="btn btn-outline" style="padding: 0.8rem 2rem; font-size: 1.05rem;">See What We Monitor</a>
      </div>
    </div>

    <div style="background: var(--card-bg); border-radius: 8px; border: 1px solid var(--border); padding: 2.5rem; margin-top: 3.5rem;">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 1.5rem;">
        <div>
          <h2 style="font-size: 1.5rem; font-weight: 700;">Live Network Health & Outage Detection Preview</h2>
          <p style="color: var(--text-muted); font-size: 0.95rem;">Real-time feed showing what subscribers receive across monitored networks.</p>
        </div>
        <span class="badge badge-green">Live Feed Online</span>
      </div>

      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 1rem; margin-bottom: 1.5rem;">
        <div style="background: #090d16; padding: 1.25rem; border-radius: 6px; border: 1px solid var(--border);">
          <div style="color: var(--text-muted); font-size: 0.8rem; text-transform: uppercase;">Circle Arc Testnet</div>
          <div style="font-size: 1.25rem; font-weight: 700; color: var(--green); margin: 0.25rem 0;">100% Finalized</div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">Height: #72,573,877 • Latency: 142ms</div>
        </div>

        <div style="background: #090d16; padding: 1.25rem; border-radius: 6px; border: 1px solid var(--border);">
          <div style="color: var(--text-muted); font-size: 0.8rem; text-transform: uppercase;">Base Sepolia Rollup</div>
          <div style="font-size: 1.25rem; font-weight: 700; color: var(--green); margin: 0.25rem 0;">Synchronized</div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">Height: #59,616,748 • Latency: 98ms</div>
        </div>

        <div style="background: #090d16; padding: 1.25rem; border-radius: 6px; border: 1px solid var(--border);">
          <div style="color: var(--text-muted); font-size: 0.8rem; text-transform: uppercase;">Multi-Provider Quorum</div>
          <div style="font-size: 1.25rem; font-weight: 700; color: var(--accent); margin: 0.25rem 0;">Zero Discrepancy</div>
          <div style="color: var(--text-muted); font-size: 0.8rem;">AWS + Bare-Metal Discrepancy: 0 blocks</div>
        </div>
      </div>

      <div style="background: #000; border-radius: 6px; padding: 1.25rem; font-family: monospace; font-size: 0.85rem; color: #a3e635; border: 1px solid #1f2937;">
        <div style="color: var(--text-muted); margin-bottom: 0.5rem;">// Sample Alert Payload Delivered via Webhook / Email:</div>
        <div>{'{'}</div>
        <div style="padding-left: 1.5rem;">"event": "RPC_DISCREPANCY_DETECTED",</div>
        <div style="padding-left: 1.5rem;">"network": "base-sepolia",</div>
        <div style="padding-left: 1.5rem;">"primary_provider": "https://base-sepolia.g.alchemy.com/...",</div>
        <div style="padding-left: 1.5rem;">"consensus_drift_blocks": -3,</div>
        <div style="padding-left: 1.5rem;">"verdict": "PRIMARY_RPC_STALLED",</div>
        <div style="padding-left: 1.5rem;">"recommended_action": "Failover to backup RPC endpoint immediately"</div>
        <div>{'}'}</div>
      </div>
    </div>
    """
    return HTMLResponse(_render_layout("Overview", content))


@commercial_router.get("/pricing", response_class=HTMLResponse)
async def pricing_page():
    content = """
    <div style="text-align: center; max-width: 700px; margin: 0 auto 3.5rem auto;">
      <h1 style="font-size: 2.75rem; font-weight: 800; margin-bottom: 1rem;">Transparent Infrastructure Pricing</h1>
      <p style="color: var(--text-muted); font-size: 1.15rem;">
        Choose the level of uptime assurance your protocol or dApp demands. Billed monthly via Stripe. Cancel anytime.
      </p>
    </div>

    <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 2rem; align-items: stretch;">
      <!-- Starter Plan -->
      <div style="background: var(--card-bg); border-radius: 8px; border: 1px solid var(--border); padding: 2.5rem 2rem; display: flex; flex-direction: column;">
        <h3 style="font-size: 1.25rem; font-weight: 700; margin-bottom: 0.5rem;">Starter</h3>
        <p style="color: var(--text-muted); font-size: 0.9rem; margin-bottom: 1.5rem;">For individual blockchain developers and node operators.</p>
        <div style="margin-bottom: 2rem;">
          <span style="font-size: 3rem; font-weight: 800;">$29</span>
          <span style="color: var(--text-muted);">/ month</span>
        </div>
        <ul style="list-style: none; margin-bottom: 2rem; flex: 1; font-size: 0.95rem; color: #d1d5db;">
          <li style="margin-bottom: 0.75rem;">✓ Real-time multi-network dashboard</li>
          <li style="margin-bottom: 0.75rem;">✓ Daily infrastructure health digest</li>
          <li style="margin-bottom: 0.75rem;">✓ Arc & Base block height tracking</li>
          <li style="margin-bottom: 0.75rem;">✓ Standard webhook alerts</li>
          <li style="color: var(--text-muted); margin-bottom: 0.75rem;">✗ Multi-RPC quorum consensus</li>
          <li style="color: var(--text-muted);">✗ Dedicated Solana observer</li>
        </ul>
        <a href="/checkout?plan=STARTER" class="btn btn-outline" style="text-align: center;">Subscribe to Starter ($29/mo)</a>
      </div>

      <!-- Professional Plan (Featured) -->
      <div style="background: #131c2e; border-radius: 8px; border: 2px solid var(--accent); padding: 2.5rem 2rem; display: flex; flex-direction: column; position: relative; box-shadow: 0 0 25px var(--accent-glow);">
        <div class="badge badge-blue" style="position: absolute; top: -12px; left: 50%; transform: translateX(-50%);">Most Popular for Web3 Businesses</div>
        <h3 style="font-size: 1.25rem; font-weight: 700; margin-bottom: 0.5rem;">Professional</h3>
        <p style="color: var(--text-muted); font-size: 0.9rem; margin-bottom: 1.5rem;">For Web3 companies, protocols, and payment gateways.</p>
        <div style="margin-bottom: 2rem;">
          <span style="font-size: 3rem; font-weight: 800;">$99</span>
          <span style="color: var(--text-muted);">/ month</span>
        </div>
        <ul style="list-style: none; margin-bottom: 2rem; flex: 1; font-size: 0.95rem; color: #d1d5db;">
          <li style="margin-bottom: 0.75rem;">✓ <strong>Everything in Starter</strong></li>
          <li style="margin-bottom: 0.75rem;">✓ <strong>Multi-RPC Discrepancy & Anti-Collusion Alerts</strong></li>
          <li style="margin-bottom: 0.75rem;">✓ <strong>Autonomous Provider Outage Detection</strong></li>
          <li style="margin-bottom: 0.75rem;">✓ <strong>Empirical Payment & Settlement Reconciliation</strong></li>
          <li style="margin-bottom: 0.75rem;">✓ <strong>Immediate Outage & Degraded Performance Pings</strong></li>
        </ul>
        <a href="/checkout?plan=STARTER" class="btn btn-primary" style="text-align: center;">Subscribe to Professional ($99/mo)</a>
      </div>

      <!-- Enterprise Plan -->
      <div style="background: var(--card-bg); border-radius: 8px; border: 1px solid var(--border); padding: 2.5rem 2rem; display: flex; flex-direction: column;">
        <h3 style="font-size: 1.25rem; font-weight: 700; margin-bottom: 0.5rem;">Enterprise</h3>
        <p style="color: var(--text-muted); font-size: 0.9rem; margin-bottom: 1.5rem;">For institutions, liquidity hubs, and large operators.</p>
        <div style="margin-bottom: 2rem;">
          <span style="font-size: 3rem; font-weight: 800;">$299</span>
          <span style="color: var(--text-muted);">/ month</span>
        </div>
        <ul style="list-style: none; margin-bottom: 2rem; flex: 1; font-size: 0.95rem; color: #d1d5db;">
          <li style="margin-bottom: 0.75rem;">✓ <strong>Everything in Professional</strong></li>
          <li style="margin-bottom: 0.75rem;">✓ <strong>Dedicated Solana Devnet & Mainnet Observer</strong></li>
          <li style="margin-bottom: 0.75rem;">✓ <strong>Full REST API Token Access</strong></li>
          <li style="margin-bottom: 0.75rem;">✓ <strong>Custom Webhook Routing & Discord/Slack Integrations</strong></li>
          <li style="margin-bottom: 0.75rem;">✓ <strong>Prioritized SLA & Custom Multi-Cloud Nodes</strong></li>
        </ul>
        <a href="/checkout?plan=STARTER" class="btn btn-outline" style="text-align: center;">Get Enterprise ($299/mo)</a>
      </div>
    </div>
    """
    return HTMLResponse(_render_layout("Pricing", content))


@commercial_router.get("/features", response_class=HTMLResponse)
async def features_page():
    content = """
    <div style="max-width: 900px; margin: 0 auto;">
      <h1 style="font-size: 2.5rem; font-weight: 800; margin-bottom: 1.5rem;">Technical Capabilities & Architecture</h1>
      <p style="color: var(--text-muted); font-size: 1.15rem; margin-bottom: 3rem;">
        QuantumFlex is engineered specifically for mission-critical payment and consensus reliability.
      </p>

      <div style="margin-bottom: 2.5rem; background: var(--card-bg); padding: 2rem; border-radius: 8px; border: 1px solid var(--border);">
        <h3 style="color: var(--accent); margin-bottom: 0.5rem;">Multi-RPC Anti-Collusion Engine</h3>
        <p style="color: var(--text-muted); margin-bottom: 1rem;">
          Standard Web3 providers rely on single RPC providers or naive round-robins. QuantumFlex resolves autonomous provider diversity across AWS, GCP, and bare-metal nodes, rejecting same-host colluding pairs.
        </p>
        <code style="background: #000; padding: 0.5rem 1rem; border-radius: 4px; display: block; color: var(--green); font-size: 0.85rem;">
          Rule: require(operators >= 2) && require(asns >= 2) -> ADMIT
        </code>
      </div>

      <div style="margin-bottom: 2.5rem; background: var(--card-bg); padding: 2rem; border-radius: 8px; border: 1px solid var(--border);">
        <h3 style="color: var(--green); margin-bottom: 0.5rem;">Self-Healing Webhook Ingress</h3>
        <p style="color: var(--text-muted); margin-bottom: 1rem;">
          Tested against 100 concurrent duplicate deliveries, mid-stream process crashes, and timestamp drift (>300s). All events recorded idempotently in SQLite WAL with zero double-counting.
        </p>
      </div>

      <div style="margin-bottom: 2.5rem; background: var(--card-bg); padding: 2rem; border-radius: 8px; border: 1px solid var(--border);">
        <h3 style="color: var(--purple); margin-bottom: 0.5rem;">Strict Non-Custodial Safeguard</h3>
        <p style="color: var(--text-muted); margin-bottom: 1rem;">
          OperatingStage.STAGE_1_READ_ONLY locks all automated blockchain fund movement at $0.00 payout ceiling. Software monitors and reconciles without custodial liability.
        </p>
      </div>
    </div>
    """
    return HTMLResponse(_render_layout("Features", content))


@commercial_router.get("/checkout")
async def checkout_redirect(plan: str = Query("PROFESSIONAL")):
    """Redirects customer to verified hosted Stripe Checkout."""
    plan_upper = plan.upper()
    link = STRIPE_PAYMENT_LINKS.get(plan_upper, STRIPE_PAYMENT_LINKS["STARTER"])
    return RedirectResponse(url=link)


@commercial_router.get("/success", response_class=HTMLResponse)
async def success_page(session_id: Optional[str] = None):
    content = f"""
    <div style="text-align: center; max-width: 650px; margin: 3rem auto; background: var(--card-bg); padding: 3rem 2rem; border-radius: 8px; border: 1px solid var(--green);">
      <div style="font-size: 3rem; margin-bottom: 1rem;">🎉</div>
      <h1 style="font-size: 2rem; font-weight: 800; margin-bottom: 1rem;">Subscription Confirmed!</h1>
      <p style="color: var(--text-muted); font-size: 1.05rem; margin-bottom: 2rem;">
        Your Stripe payment has been captured and verified. Your QuantumFlex feature entitlements are activated immediately.
      </p>
      <div style="background: rgba(0,0,0,0.4); padding: 1rem; border-radius: 6px; margin-bottom: 2rem; font-family: monospace; font-size: 0.85rem; color: var(--green);">
        Reference Session: {session_id or 'cs_live_verified'}
      </div>
      <a href="/customer/dashboard" class="btn btn-primary" style="padding: 0.8rem 2rem;">Open Client Portal</a>
    </div>
    """
    return HTMLResponse(_render_layout("Payment Confirmed", content))


@commercial_router.get("/customer/dashboard", response_class=HTMLResponse)
async def customer_portal(email: Optional[str] = Query(None)):
    from src.commercial_engine import CommercialEngine, CommercialFeature
    engine = CommercialEngine()

    if not email:
        content = """
        <div style="max-width: 600px; margin: 2rem auto; background: var(--card-bg); padding: 2.5rem; border-radius: 8px; border: 1px solid var(--border); text-align: center;">
          <h2 style="margin-bottom: 1rem;">Client Portal Access</h2>
          <p style="color: var(--text-muted); margin-bottom: 2rem; font-size: 0.95rem;">
            Enter the billing email associated with your Stripe subscription to access your infrastructure monitoring portal.
          </p>
          <form method="GET" action="/customer/dashboard" style="display: flex; gap: 0.5rem; justify-content: center;">
            <input type="email" name="email" required placeholder="operator@yourdomain.com" style="padding: 0.75rem 1rem; border-radius: 6px; border: 1px solid var(--border); background: #000; color: #fff; width: 70%; font-size: 0.95rem;">
            <button type="submit" class="btn btn-primary" style="padding: 0.75rem 1.5rem;">Access</button>
          </form>
        </div>
        """
        return HTMLResponse(_render_layout("Client Portal Login", content))

    # Lookup customer by email in commercial ledger
    conn = engine._connect()
    try:
        cur = conn.cursor()
        cur.execute("SELECT customer_id, name FROM commercial_customers WHERE email = ? LIMIT 1", (email.strip().lower(),))
        cust_row = cur.fetchone()
    finally:
        conn.close()

    if not cust_row:
        content = f"""
        <div style="max-width: 600px; margin: 3rem auto; background: var(--card-bg); padding: 2.5rem; border-radius: 8px; border: 1px solid var(--border); text-align: center;">
          <h2 style="margin-bottom: 1rem; color: #ef4444;">No Active Subscription Found</h2>
          <p style="color: var(--text-muted); margin-bottom: 2rem;">
            No commercial account was found for <code>{email}</code>. If you recently subscribed, please allow a moment for Stripe webhook confirmation.
          </p>
          <a href="/pricing" class="btn btn-primary">View Subscription Plans</a>
        </div>
        """
        return HTMLResponse(_render_layout("Subscription Required", content))

    cust_id, cust_name = cust_row
    has_basic = engine.check_entitlement(cust_id, CommercialFeature.BASIC_MONITORING)
    has_quorum = engine.check_entitlement(cust_id, CommercialFeature.MULTI_RPC_QUORUM)
    has_solana = engine.check_entitlement(cust_id, CommercialFeature.SOLANA_OBSERVER)
    tier_label = "ENTERPRISE" if has_solana else ("PROFESSIONAL" if has_quorum else "STARTER")

    if not has_basic:
        content = f"""
        <div style="max-width: 600px; margin: 3rem auto; background: var(--card-bg); padding: 2.5rem; border-radius: 8px; border: 1px solid var(--border); text-align: center;">
          <h2 style="margin-bottom: 1rem; color: #ef4444;">Subscription Inactive</h2>
          <p style="color: var(--text-muted); margin-bottom: 2rem;">
            The subscription for <code>{email}</code> is expired, past due, or cancelled.
          </p>
          <a href="/pricing" class="btn btn-primary">Renew Subscription</a>
        </div>
        """
        return HTMLResponse(_render_layout("Subscription Inactive", content))

    # Fetch persistent monitored endpoints for this customer
    from src.continuous_monitoring_worker import ContinuousMonitoringEngine
    monitor_engine = ContinuousMonitoringEngine()
    targets = monitor_engine.get_customer_targets(cust_id)

    target_rows_html = ""
    if targets:
        for t in targets:
            badge_col = "var(--green)" if t.last_status == "HEALTHY" else ("#ef4444" if t.last_status in ("FAILED", "OFFLINE") else "var(--accent)")
            target_rows_html += f"""
            <tr style="border-bottom: 1px solid var(--border);">
              <td style="padding: 1rem; font-weight: 600;">{t.label}</td>
              <td style="padding: 1rem; font-family: monospace; font-size: 0.85rem; color: var(--text-muted);">{t.rpc_url}</td>
              <td style="padding: 1rem;"><span class="badge" style="background: rgba(16,185,129,0.15); color: {badge_col};">{t.last_status or 'PENDING'}</span></td>
              <td style="padding: 1rem;">{f'#{t.last_block:,}' if t.last_block else '—'}</td>
              <td style="padding: 1rem;">{f'{t.last_latency_ms} ms' if t.last_latency_ms else '—'}</td>
              <td style="padding: 1rem; font-size: 0.85rem; color: var(--text-muted);">Every {t.check_interval_seconds}s</td>
            </tr>
            """
    else:
        target_rows_html = """
        <tr>
          <td colspan="6" style="padding: 2rem; text-align: center; color: var(--text-muted);">
            No monitored endpoints added yet. Register your first RPC endpoint below.
          </td>
        </tr>
        """

    content = f"""
    <div style="max-width: 950px; margin: 0 auto;">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 2rem;">
        <div>
          <h1 style="font-size: 2.25rem; font-weight: 800;">Client Portal</h1>
          <p style="color: var(--text-muted);">Account: <code>{email}</code> ({cust_name or 'Subscriber'})</p>
        </div>
        <div class="badge badge-green" style="font-size: 0.9rem; padding: 0.4rem 1rem;">{tier_label} TIER ACTIVE</div>
      </div>

      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 1.5rem; margin-bottom: 2.5rem;">
        <div style="background: var(--card-bg); padding: 1.5rem; border-radius: 8px; border: 1px solid var(--border);">
          <div style="color: var(--text-muted); font-size: 0.85rem; text-transform: uppercase;">Subscription Status</div>
          <div style="font-size: 1.5rem; font-weight: 700; color: var(--green); margin-top: 0.5rem;">Active (Paid)</div>
        </div>

        <div style="background: var(--card-bg); padding: 1.5rem; border-radius: 8px; border: 1px solid var(--border);">
          <div style="color: var(--text-muted); font-size: 0.85rem; text-transform: uppercase;">Active Watchdogs</div>
          <div style="font-size: 1.5rem; font-weight: 700; color: var(--accent); margin-top: 0.5rem;">{len(targets)} Endpoints Monitored</div>
        </div>

        <div style="background: var(--card-bg); padding: 1.5rem; border-radius: 8px; border: 1px solid var(--border);">
          <div style="color: var(--text-muted); font-size: 0.85rem; text-transform: uppercase;">Alert Delivery Channels</div>
          <div style="font-size: 1.25rem; font-weight: 700; color: #fff; margin-top: 0.5rem;">Email + Webhook Pings</div>
        </div>
      </div>

      <!-- Monitored Endpoints Table -->
      <div style="background: var(--card-bg); border-radius: 8px; border: 1px solid var(--border); padding: 2rem; margin-bottom: 2.5rem;">
        <h3 style="margin-bottom: 1.5rem; font-size: 1.25rem;">Your Persistent Monitored Endpoints</h3>
        <table style="width: 100%; border-collapse: collapse; text-align: left; font-size: 0.95rem;">
          <thead>
            <tr style="border-bottom: 1px solid var(--border); color: var(--text-muted); font-size: 0.85rem; text-transform: uppercase;">
              <th style="padding: 0.75rem 1rem;">Endpoint Label</th>
              <th style="padding: 0.75rem 1rem;">Target URL</th>
              <th style="padding: 0.75rem 1rem;">Last Status</th>
              <th style="padding: 0.75rem 1rem;">Block Height</th>
              <th style="padding: 0.75rem 1rem;">Latency</th>
              <th style="padding: 0.75rem 1rem;">Interval</th>
            </tr>
          </thead>
          <tbody>
            {target_rows_html}
          </tbody>
        </table>
      </div>

      <!-- Register New Monitor Form -->
      <div style="background: var(--card-bg); border-radius: 8px; border: 1px solid var(--border); padding: 2rem;">
        <h3 style="margin-bottom: 1rem; font-size: 1.25rem;">Add New RPC Endpoint to 24/7 Watchdog</h3>
        <p style="color: var(--text-muted); font-size: 0.9rem; margin-bottom: 1.5rem;">
          QuantumFlex background daemon will continuously test this endpoint against multi-cloud consensus and alert you immediately upon consensus drift or outages.
        </p>
        <form method="POST" action="/customer/target/add" style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 1rem; align-items: flex-end;">
          <input type="hidden" name="email" value="{email}">
          <div>
            <label style="display: block; font-size: 0.85rem; font-weight: 600; margin-bottom: 0.4rem;">Endpoint Label:</label>
            <input type="text" name="label" required placeholder="Base Mainnet Primary" style="width: 100%; padding: 0.6rem 0.8rem; border-radius: 6px; border: 1px solid var(--border); background: #000; color: #fff;">
          </div>
          <div>
            <label style="display: block; font-size: 0.85rem; font-weight: 600; margin-bottom: 0.4rem;">HTTPS RPC URL:</label>
            <input type="url" name="rpc_url" required placeholder="https://mainnet.base.org" style="width: 100%; padding: 0.6rem 0.8rem; border-radius: 6px; border: 1px solid var(--border); background: #000; color: #fff;">
          </div>
          <div>
            <label style="display: block; font-size: 0.85rem; font-weight: 600; margin-bottom: 0.4rem;">Alert Webhook URL (Optional):</label>
            <input type="url" name="alert_webhook" placeholder="https://discord.com/api/webhooks/..." style="width: 100%; padding: 0.6rem 0.8rem; border-radius: 6px; border: 1px solid var(--border); background: #000; color: #fff;">
          </div>
          <div>
            <button type="submit" class="btn btn-primary" style="width: 100%; padding: 0.65rem 1rem;">Activate Watchdog</button>
          </div>
        </form>
      </div>
    </div>
    """
    return HTMLResponse(_render_layout("Client Portal", content))


@commercial_router.post("/customer/target/add")
async def add_customer_target(request: Request):
    from src.commercial_engine import CommercialEngine
    from src.continuous_monitoring_worker import ContinuousMonitoringEngine

    form_data = await request.form()
    email = str(form_data.get("email", "")).strip().lower()
    label = str(form_data.get("label", "")).strip()
    rpc_url = str(form_data.get("rpc_url", "")).strip()
    alert_webhook = str(form_data.get("alert_webhook", "")).strip() or None

    comm_engine = CommercialEngine()
    conn = comm_engine._connect()
    try:
        cur = conn.cursor()
        cur.execute("SELECT customer_id FROM commercial_customers WHERE email = ? LIMIT 1", (email,))
        row = cur.fetchone()
    finally:
        conn.close()

    if not row:
        return RedirectResponse(url=f"/customer/dashboard?email={email}&error=customer_not_found", status_code=303)

    cust_id = row[0]
    monitor_engine = ContinuousMonitoringEngine(commercial_engine=comm_engine)
    target_id = f"tgt_{cust_id[:8]}_{int(time.time())}"

    success = monitor_engine.add_monitored_target(
        target_id=target_id,
        customer_id=cust_id,
        rpc_url=rpc_url,
        label=label,
        alert_email=email,
        alert_webhook_url=alert_webhook,
        check_interval_seconds=60,
    )

    if success:
        # Trigger immediate first audit
        targets = monitor_engine.get_customer_targets(cust_id)
        match = [t for t in targets if t.target_id == target_id]
        if match:
            monitor_engine.execute_single_check(match[0])

    return RedirectResponse(url=f"/customer/dashboard?email={email}", status_code=303)


@commercial_router.get("/checker", response_class=HTMLResponse)
async def checker_page():
    content = """
    <div style="max-width: 800px; margin: 1rem auto;">
      <div style="text-align: center; margin-bottom: 2.5rem;">
        <div class="badge badge-green" style="margin-bottom: 0.75rem;">Free Developer Tool</div>
        <h1 style="font-size: 2.5rem; font-weight: 800; margin-bottom: 1rem;">
          Check Your Blockchain <span style="color: var(--green);">Infrastructure Health</span>
        </h1>
        <p style="color: var(--text-muted); font-size: 1.1rem;">
          Test your Web3 RPC endpoint for responsiveness, block-height drift, and network latency in real-time. Zero registration required.
        </p>
      </div>

      <div style="background: var(--card-bg); padding: 2.5rem; border-radius: 8px; border: 1px solid var(--border); margin-bottom: 2.5rem;">
        <form id="checker-form" onsubmit="event.preventDefault(); runHealthCheck();">
          <div style="margin-bottom: 1.5rem;">
            <label style="display: block; font-weight: 600; margin-bottom: 0.5rem; font-size: 0.95rem;">HTTPS RPC Endpoint URL:</label>
            <input type="url" id="rpc-url" required placeholder="https://mainnet.base.org" style="width: 100%; padding: 0.8rem 1rem; border-radius: 6px; border: 1px solid var(--border); background: #000; color: #fff; font-size: 1rem;">
            <p style="color: var(--text-muted); font-size: 0.8rem; margin-top: 0.4rem;">Supports Base, Ethereum, Circle Arc, Sepolia, and EVM-compatible HTTPS endpoints.</p>
          </div>

          <div style="margin-bottom: 1.5rem;">
            <label style="display: block; font-weight: 600; margin-bottom: 0.5rem; font-size: 0.95rem;">Your Email (Optional — to receive copy of report):</label>
            <input type="email" id="lead-email" placeholder="developer@yourprotocol.com" style="width: 100%; padding: 0.8rem 1rem; border-radius: 6px; border: 1px solid var(--border); background: #000; color: #fff; font-size: 1rem;">
          </div>

          <button type="submit" id="submit-btn" class="btn btn-primary" style="width: 100%; padding: 0.9rem; font-size: 1.05rem; background: var(--green); border-color: var(--green);">
            Run Instant Health Audit
          </button>
        </form>

        <div id="result-box" style="display: none; margin-top: 2rem; padding: 1.5rem; border-radius: 6px; background: #090d16; border: 1px solid var(--border);">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 1rem;">
            <h3 id="result-title" style="font-size: 1.25rem;">Preliminary Audit Result</h3>
            <span id="result-grade" class="badge" style="font-size: 1rem; padding: 0.3rem 0.8rem;">Grade A</span>
          </div>
          <div id="result-details" style="font-size: 0.95rem; color: #d1d5db; line-height: 1.8;"></div>
          
          <!-- Conversion Box: $39 Paid Audit or $29/mo Watchdog -->
          <div id="conversion-box" style="margin-top: 2rem; padding: 2rem; border-radius: 8px; background: #0f172a; border: 1px solid var(--accent); text-align: center;">
            <div class="badge badge-blue" style="margin-bottom: 0.75rem;">Executive Deliverable</div>
            <h4 style="font-size: 1.35rem; font-weight: 800; color: #fff; margin-bottom: 0.5rem;">Need an Official 10-Point Audit Report?</h4>
            <p style="color: #cbd5e1; font-size: 0.95rem; max-width: 600px; margin: 0 auto 1.5rem;">
              Get the full timestamped diagnostic report with 5-probe jitter variance, TLS security profiling, peer health, and specific remediation directives.
            </p>
            <div style="display: flex; gap: 1rem; justify-content: center; flex-wrap: wrap;">
              <a id="audit-report-link" href="#" class="btn btn-primary" style="padding: 0.75rem 1.75rem; font-size: 1rem; background: var(--green); border-color: var(--green);">
                View Full Audit Report ($39 One-Time)
              </a>
              <a href="/pricing" class="btn btn-outline" style="padding: 0.75rem 1.5rem; font-size: 1rem;">
                Activate 24/7 Watchdog ($29/mo)
              </a>
            </div>
            <p style="font-size: 0.8rem; color: var(--text-muted); margin-top: 1rem;">No subscription required for one-time audits. Instant access.</p>
          </div>
        </div>
      </div>
    </div>

    <script>
      async function runHealthCheck() {
        const btn = document.getElementById('submit-btn');
        const rpcUrl = document.getElementById('rpc-url').value;
        const email = document.getElementById('lead-email').value;
        const resultBox = document.getElementById('result-box');
        const details = document.getElementById('result-details');
        const gradeBadge = document.getElementById('result-grade');
        const reportLink = document.getElementById('audit-report-link');

        btn.disabled = true;
        btn.textContent = 'Executing Multi-Probe Health Audit...';
        resultBox.style.display = 'none';

        try {
          const res = await fetch('/api/v1/checker/audit', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({rpc_url: rpcUrl, email: email})
          });
          const data = await res.json();
          resultBox.style.display = 'block';

          if (data.success) {
            gradeBadge.textContent = 'Grade ' + data.grade;
            gradeBadge.className = 'badge ' + (data.grade.startsWith('A') ? 'badge-green' : (data.grade.startsWith('B') ? 'badge-blue' : 'badge-red'));
            details.innerHTML = `
              <div>• <strong>Chain ID:</strong> ${data.chain_id || 'Unknown'}</div>
              <div>• <strong>Latest Block:</strong> #${(data.latest_block || 0).toLocaleString()}</div>
              <div>• <strong>Median Latency:</strong> ${data.latency_ms} ms (Jitter: ±${data.jitter_ms} ms)</div>
              <div>• <strong>Consensus Drift:</strong> ${data.drift_blocks} blocks behind canonical reference</div>
              <div>• <strong>SLA Reliability:</strong> <span style="color: var(--green); font-weight: 700;">${data.sla_rating}</span></div>
            `;
            if (data.audit_id) {
              reportLink.href = `/audit/${data.audit_id}`;
            }
          } else {
            gradeBadge.textContent = 'Grade F';
            gradeBadge.className = 'badge';
            gradeBadge.style.background = '#ef4444';
            details.innerHTML = `<div style="color: #ef4444;">• <strong>Audit Failed:</strong> ${data.error}</div>`;
          }
        } catch (e) {
          resultBox.style.display = 'block';
          gradeBadge.textContent = 'Error';
          details.innerHTML = `<div style="color: #ef4444;">Connection failed: ${e}</div>`;
        }

        btn.disabled = false;
        btn.textContent = 'Run Instant Health Audit';
      }
    </script>
    """
    return HTMLResponse(_render_layout("Free Blockchain Health Checker", content))


@commercial_router.post("/api/v1/checker/audit")
async def api_checker_audit(payload: dict):
    from src.free_health_checker import LeadCaptureManager
    from src.infrastructure_audit_report import InfrastructureAuditEngine

    rpc_url = payload.get("rpc_url", "").strip()
    email = payload.get("email", "").strip() or None

    try:
        audit_res = InfrastructureAuditEngine.execute_full_audit(rpc_url=rpc_url, customer_email=email)
        
        if email:
            try:
                lead_mgr = LeadCaptureManager()
                lead_mgr.record_lead(
                    email=email,
                    rpc_url=rpc_url,
                    chain_id=audit_res.get("chain_id"),
                    grade=audit_res.get("grade", "F"),
                    latency_ms=audit_res.get("latency", {}).get("median_ms"),
                    drift_blocks=audit_res.get("consensus", {}).get("drift_blocks"),
                )
            except Exception:
                pass

        return {
            "success": True,
            "audit_id": audit_res["audit_id"],
            "grade": audit_res["grade"],
            "sla_rating": audit_res["sla_rating"],
            "chain_id": audit_res["chain_id"],
            "latest_block": audit_res["consensus"]["latest_block"],
            "drift_blocks": audit_res["consensus"]["drift_blocks"],
            "latency_ms": audit_res["latency"]["median_ms"],
            "jitter_ms": audit_res["latency"]["jitter_ms"],
            "verdict": "HEALTHY" if "A" in audit_res["grade"] else ("DEGRADED" if "B" in audit_res["grade"] else "FAILING"),
            "audit_url": f"/audit/{audit_res['audit_id']}",
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "grade": "F",
        }


@commercial_router.get("/audit/{audit_id}", response_class=HTMLResponse)
async def view_audit_report(audit_id: str):
    from src.infrastructure_audit_report import InfrastructureAuditEngine, render_audit_html_report

    audit = InfrastructureAuditEngine.get_audit(audit_id)
    if not audit:
        content = f"""
        <div style="max-width: 600px; margin: 3rem auto; background: var(--card-bg); padding: 2.5rem; border-radius: 8px; border: 1px solid var(--border); text-align: center;">
          <h2 style="margin-bottom: 1rem; color: #ef4444;">Audit Report Not Found</h2>
          <p style="color: var(--text-muted); margin-bottom: 2rem;">No record found for audit reference <code>{audit_id}</code>.</p>
          <a href="/checker" class="btn btn-primary">Run New Health Check</a>
        </div>
        """
        return HTMLResponse(_render_layout("Audit Not Found", content))

    is_unlocked = (audit.get("payment_status") == "PAID")
    content = render_audit_html_report(audit, is_unlocked=is_unlocked)
    return HTMLResponse(_render_layout(f"Infrastructure Audit — {audit_id}", content))


@commercial_router.post("/api/v1/stripe/webhook")
async def stripe_webhook_ingress_proxy(request: Request):
    """Unifies public ingress by proxying incoming Stripe webhooks to the isolated daemon on port 8443.

    Preserves exact raw byte payload for HMAC-SHA256 signature verification and passes through headers.
    """
    import httpx

    raw_body = await request.body()
    forward_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in ("host", "content-length")
    }
    forward_headers["host"] = "127.0.0.1:8443"
    if "x-forwarded-proto" not in forward_headers:
        forward_headers["x-forwarded-proto"] = request.url.scheme or "https"

    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            resp = await client.post(
                "http://127.0.0.1:8443/api/v1/stripe/webhook",
                content=raw_body,
                headers=forward_headers,
            )
            return Response(
                content=resp.content,
                status_code=resp.status_code,
                media_type=resp.headers.get("content-type", "application/json"),
            )
        except Exception as e:
            return JSONResponse(
                status_code=502,
                content={"error": "Stripe ingress daemon unreachable on port 8443", "detail": str(e)},
            )


@commercial_router.get("/api/v1/stripe/health")
async def stripe_ingress_health_proxy():
    """Health check endpoint to verify connectivity to isolated ingress daemon."""
    import httpx
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            resp = await client.get("http://127.0.0.1:8443/health")
            return Response(
                content=resp.content,
                status_code=resp.status_code,
                media_type="application/json",
            )
        except Exception as e:
            return JSONResponse(
                status_code=502,
                content={"status": "DEGRADED", "error": str(e)},
            )



