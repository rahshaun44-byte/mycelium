import hmac
#!/usr/bin/env python3
"""
A.M.A.R.A. Sync Dashboard — Quantum Flex
==========================================
Premium real-time dashboard. Pulls ALL telemetry from the unified
PostgreSQL state-bus (amara-matrix). NO flat-file silos.
  - sentinel_ledger (Euclidean Drive telemetry)
  - memory_logs (Sentinel/Amara decisions)
  - integrity_registry (cryptographic baseline)
  - Athena node /health (RAG node status)
  - Ollama /api/tags (model inventory)
Port: 8000 (127.0.0.1 — Zero-Trust, Tailscale handles mesh routing)
"""

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional, List

import httpx
from pydantic import BaseModel
from fastapi import FastAPI, Request, Header, HTTPException, WebSocket, WebSocketDisconnect, BackgroundTasks
from fastapi.responses import HTMLResponse, JSONResponse

# Add parent dir to path to import Sentinel logic
sys.path.append(str(Path(__file__).parent.parent))
try:
    from sentinel.sentinel import update_opa_threat_flag
except ImportError:
    def update_opa_threat_flag(alg, status): pass

try:
    from sentinel.invariant_gate import evaluate_all_invariants
except Exception:
    evaluate_all_invariants = None

# ── PostgreSQL (optional — falls back gracefully) ─────────────────────────────
try:
    import psycopg2
    import psycopg2.extras
    PG_AVAILABLE = True
except ImportError:
    PG_AVAILABLE = False

PG_CONFIG = {
    "host": os.environ.get("DB_HOST", "127.0.0.1"),
    "port": int(os.environ.get("DB_PORT", 5432)),
    "dbname": os.environ.get("DB_NAME", "telemetry"),
    "user": os.environ.get("DB_USER", os.environ.get("GHOSTNODE_DB_USER", "ghostnode")),
    "password": os.environ.get("DB_PASSWORD", os.environ.get("GHOSTNODE_DB_PASSWORD", "")),
    "connect_timeout": 1,
}

# ── Local Inference Engine (A.T.H.E.N.A Vectors) ──────────────────────────────
try:
    from sentence_transformers import SentenceTransformer
    # BAAI/bge-small-en-v1.5 is a highly optimized 384-dimensional embedding model
    embedding_engine = SentenceTransformer('BAAI/bge-small-en-v1.5')
except ImportError:
    embedding_engine = None


def check_dashboard_api_key(x_api_key: Optional[str]):
    expected_key = os.environ.get("DASHBOARD_API_KEY")
    if not expected_key:
        raise HTTPException(status_code=503, detail="Server misconfiguration: DASHBOARD_API_KEY unset.")
    if not x_api_key or not hmac.compare_digest(x_api_key, expected_key):
        raise HTTPException(status_code=403, detail="Invalid API Key. Zero-Trust Violation.")

app = FastAPI(title="A.M.A.R.A. Dashboard", version="2.0.0")

from sentinel import browser_guard
browser_guard.install(app, app_name="amara-dashboard")

# Mount QuantumFlex Commercial Launch v1.0 customer-facing web routes
from src.commercial_routes import commercial_router
app.include_router(commercial_router)

# Launch Continuous Monitoring Engine background daemon (Growth Engine v2.0)
try:
    from src.continuous_monitoring_worker import ContinuousMonitoringEngine
    monitor_engine = ContinuousMonitoringEngine()
    monitor_engine.start_background_daemon(poll_interval=15.0)
except Exception as e:
    print(f"[GROWTH_ENGINE] Failed to start monitor worker: {e}")

ATHENA_URL   = os.environ.get("ATHENA_URL", "http://127.0.0.1:8001")
OLLAMA_URL   = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
API_NODE_URL = os.environ.get("API_NODE_URL", "http://127.0.0.1:8080")

# ── WebSocket Manager ─────────────────────────────────────────────────────────
class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        for connection in self.active_connections:
            try:
                await connection.send_json(message)
            except Exception:
                pass

manager = ConnectionManager()

_last_pg_check = 0
_pg_alive = False

def _get_db_conn():
    global _last_pg_check, _pg_alive
    if not PG_AVAILABLE:
        return None
    import time
    now = time.time()
    if now - _last_pg_check < 10 and not _pg_alive:
        return None
    try:
        conn = psycopg2.connect(**PG_CONFIG)
        _pg_alive = True
        _last_pg_check = now
        return conn
    except Exception:
        _pg_alive = False
        _last_pg_check = now
        return None

# ── Data helpers ──────────────────────────────────────────────────────────────
def get_sentinel_drive(limit: int = 1) -> dict:
    """Pulls the latest Euclidean Drive telemetry from sentinel_ledger."""
    _DB_OFFLINE = {"drive_score": None, "status": "ERROR_DB_OFFLINE", "cpu_usage": None, "mem_usage": None, "io_wait": None, "hash_penalty": None}
    conn = _get_db_conn()
    if not conn:
        return _DB_OFFLINE
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT * FROM sentinel_ledger ORDER BY id DESC LIMIT %s", (limit,))
        row = cur.fetchone()
        cur.close()
        conn.close()
        if row:
            return dict(row)
        return {"drive_score": 0.0, "status": "NO_DATA", "cpu_usage": 0.0, "mem_usage": 0.0, "io_wait": 0.0, "hash_penalty": 0}
    except Exception:
        return _DB_OFFLINE


def get_sentinel_history(limit: int = 10) -> list:
    """Pulls recent Sentinel drive history from sentinel_ledger."""
    conn = _get_db_conn()
    if not conn:
        return []
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT * FROM sentinel_ledger ORDER BY id DESC LIMIT %s", (limit,))
        rows = [dict(r) for r in cur.fetchall()]
        cur.close()
        conn.close()
        return rows
    except Exception:
        return []


def get_integrity_status() -> dict:
    """Reads the integrity_registry for cryptographic baseline status."""
    _DB_OFFLINE = {"node_id": "quantum-core", "lockout_status": None, "status": "ERROR_DB_OFFLINE"}
    conn = _get_db_conn()
    if not conn:
        return _DB_OFFLINE
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT * FROM integrity_registry LIMIT 1")
        row = cur.fetchone()
        cur.close()
        conn.close()
        return dict(row) if row else {"node_id": "quantum-core", "lockout_status": None, "status": "NO_REGISTRY_ENTRY"}
    except Exception:
        return _DB_OFFLINE


def get_pg_history(limit: int = 10) -> list:
    conn = _get_db_conn()
    if not conn:
        return []
    try:
        cur  = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("""
            SELECT timestamp, iowait_pct, ram_used_pct, swap_used_mb,
                   cpu_load_1m, status
            FROM telemetry_log
            ORDER BY timestamp DESC LIMIT %s
        """, (limit,))
        rows = [dict(r) for r in cur.fetchall()]
        cur.close()
        conn.close()
        return rows
    except Exception:
        return []


def get_throttle_events(limit: int = 5) -> list:
    conn = _get_db_conn()
    if not conn:
        return []
    try:
        cur  = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("""
            SELECT timestamp, trigger_metric, trigger_value,
                   threshold, action, result
            FROM throttle_events
            ORDER BY timestamp DESC LIMIT %s
        """, (limit,))
        rows = [dict(r) for r in cur.fetchall()]
        cur.close()
        conn.close()
        return rows
    except Exception:
        return []


async def probe_athena() -> dict:
    try:
        async with httpx.AsyncClient(timeout=1.0) as c:
            r = await c.get(f"{ATHENA_URL}/health")
            return r.json()
    except Exception as e:
        return {"status": "OFFLINE", "error": str(e)}


async def probe_ollama() -> dict:
    try:
        async with httpx.AsyncClient(timeout=1.0) as c:
            r = await c.get(f"{OLLAMA_URL}/api/tags")
            models = [m["name"] for m in r.json().get("models", [])]
            return {"status": "ONLINE", "models": models}
    except Exception as e:
        return {"status": "OFFLINE", "error": str(e)}


def get_live_mesh_nodes() -> list:
    """Returns live mesh posture separating Connectivity, Identity, Authorization, and Trust across all 4 enrolled nodes."""
    from mcp_layer.ip_collision_guard import ENROLLED_MESH_IDENTITIES, ip_collision_guard

    catalog = {
        "qfx-yoga": {
            "name": "Lenovo Yoga 7 (Primary Sovereign Engine)",
            "ip": "100.72.3.123",
            "role": "Primary Sovereign Host Engine & Local AI",
            "hardware_trust": "Pluton TPM 2.0 Matched (0x1c00010)",
            "solvency": "ADMIT (R >= O)",
            "pqc_cipher": "ML-KEM-768 / ML-DSA-65",
        },
        "g6pro": {
            "name": "HP ProBook 450 G6 (Kafka Broker & Worker)",
            "ip": "100.110.134.92",
            "role": "Dedicated Kafka 4.3.1 KRaft Broker & Secondary Worker",
            "hardware_trust": "TPM 2.0 Attested Secondary Infrastructure",
            "solvency": "ADMIT (Telemetry & Stream Processing)",
            "pqc_cipher": "SASL_SSL + WireGuard / ML-KEM-768 Stream",
        },
        "qfx-pixel": {
            "name": "Pixel 11 Pro (Mobile Tactical Cockpit)",
            "ip": "100.108.225.93",
            "serial": "65290DLKX002JD",
            "role": "Chief Architect Tactical HUD & Titan-M3 StrongBox",
            "hardware_trust": "Google Titan-M3 StrongBox HSM (Signed Beacon)",
            "solvency": "ADMIT (R >= O)",
            "pqc_cipher": "ML-KEM-768 / StrongBox P-256",
        },
        "qfx-pavilion": {
            "name": "HP Pavilion p7-1010t (Quarantined Legacy Sandbox)",
            "ip": "100.78.1.94",
            "role": "Quarantined Legacy Worker (Sandbox Only, Zero Inbound Rights)",
            "hardware_trust": "LEGACY_SOFTWARE_TRUST (Celeron 450, 2 GB RAM, Legacy BIOS, No TPM — UNVERIFIED)",
            "solvency": "QUARANTINED (Zero Inbound Rights to Yoga/Pixel)",
            "pqc_cipher": "Standard WireGuard",
        },
    }

    def _build_entry(
        nid: str,
        *,
        online: bool,
        observed_ip: Optional[str],
        observed_pubkey: Optional[str],
        latency: str,
    ) -> dict:
        meta = dict(catalog[nid])
        enrolled = ENROLLED_MESH_IDENTITIES.get(nid)
        ip_val = observed_ip or meta["ip"]

        key_matches = bool(
            enrolled
            and observed_pubkey
            and observed_pubkey == enrolled.tailscale_pubkey
            and ip_val == enrolled.tailscale_ip
            and not ip_collision_guard.is_ip_collided(ip_val)
        )
        is_quarantined = bool(enrolled and enrolled.is_quarantined)

        connectivity = "ONLINE" if online else "OFFLINE"
        identity = "VERIFIED" if key_matches else "UNVERIFIED"
        hardware_integrity = "ATTESTED" if (key_matches and not is_quarantined) else "UNVERIFIED"
        identity_scope = (
            "TAILSCALE_NODEKEY_ONLY_NO_HW_ATTESTATION"
            if (key_matches and is_quarantined)
            else ("TAILSCALE_NODEKEY_AND_ENROLLED_HW" if key_matches else "UNVERIFIED")
        )
        authorization = "AUTHORIZED" if (key_matches and not is_quarantined) else "RESTRICTED"
        trust = "TRUSTED" if (key_matches and not is_quarantined) else "QUARANTINED"

        entry = {
            "id": nid,
            **meta,
            "ip": ip_val,
            "status": connectivity,
            "connectivity": connectivity,
            "identity": identity,
            "identity_scope": identity_scope,
            "hardware_integrity": hardware_integrity,
            "authorization": authorization,
            "trust": trust,
            "latency": latency,
        }
        return entry

    observed: dict[str, dict] = {}
    try:
        res = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=1.5)
        if res.returncode == 0:
            data = json.loads(res.stdout)
            backend_running = data.get("BackendState", "Running") == "Running"
            if backend_running:
                self_node = data.get("Self", {})
                self_ips = [ip for ip in self_node.get("TailscaleIPs", []) if ":" not in ip]
                self_ip = self_ips[0] if self_ips else catalog["qfx-yoga"]["ip"]
                # Fail closed: never substitute enrolled key if Tailscale omits Self.PublicKey
                self_pub = self_node.get("PublicKey") or None
                self_online = bool(self_node.get("Online", False))
                observed["qfx-yoga"] = _build_entry(
                    "qfx-yoga",
                    online=self_online,
                    observed_ip=self_ip,
                    observed_pubkey=self_pub,
                    latency="0.1ms (Host Local)" if self_online else "Offline",
                )

                peers = data.get("Peer", {})
                for _pkey, peer in peers.items():
                    hostname = (peer.get("HostName") or "").lower()
                    dnsname = (peer.get("DNSName") or "").rstrip(".").lower()
                    v4_ips = [ip for ip in peer.get("TailscaleIPs", []) if ":" not in ip]
                    primary_ip = v4_ips[0] if v4_ips else None
                    pub_key = peer.get("PublicKey") or None
                    is_online = bool(peer.get("Online", False))
                    cur_addr = peer.get("CurAddr") or ""

                    matched_nid = None
                    for cand_nid, enr in ENROLLED_MESH_IDENTITIES.items():
                        if cand_nid == "qfx-yoga":
                            continue
                        if primary_ip == enr.tailscale_ip:
                            matched_nid = cand_nid
                            break
                    if matched_nid is None:
                        if "pixel" in hostname or "pixel" in dnsname:
                            matched_nid = "qfx-pixel"
                        elif "pavilion" in hostname or "pavilion" in dnsname:
                            matched_nid = "qfx-pavilion"
                        elif "g6" in hostname or "g6" in dnsname:
                            matched_nid = "g6pro"

                    if matched_nid is None:
                        continue

                    if is_online:
                        lat = "WireGuard Direct" if cur_addr else "DERP Relay"
                    else:
                        lat = "Offline"

                    observed[matched_nid] = _build_entry(
                        matched_nid,
                        online=is_online,
                        observed_ip=primary_ip,
                        observed_pubkey=pub_key,
                        latency=lat,
                    )
    except Exception:
        pass

    # Fail-closed fallback: any node not observed from a live Running tailscale daemon
    # (including qfx-yoga when Tailscale is down) defaults to OFFLINE / UNVERIFIED / RESTRICTED / QUARANTINED.
    ordered_ids = ("qfx-yoga", "g6pro", "qfx-pixel", "qfx-pavilion")
    nodes = []
    for nid in ordered_ids:
        if nid in observed:
            nodes.append(observed[nid])
        else:
            nodes.append(
                _build_entry(
                    nid,
                    online=False,
                    observed_ip=catalog[nid]["ip"],
                    observed_pubkey=None,
                    latency="Tailscale Unavailable (Fail-Closed)",
                )
            )
    return nodes


def _pill_style(kind: str, val: str) -> tuple[str, str]:
    if val in ("ONLINE", "VERIFIED", "ATTESTED", "AUTHORIZED", "TRUSTED"):
        return "var(--green)", "rgba(0,255,136,0.12)"
    if val in ("QUARANTINED", "RESTRICTED"):
        return "var(--yellow)", "rgba(255,204,0,0.14)"
    if val == "UNVERIFIED":
        return "var(--red, #ff5566)", "rgba(255,85,102,0.14)"
    return "var(--text-muted)", "rgba(255,255,255,0.06)"


def generate_mesh_nodes_html(nodes: list) -> str:
    html_out = ""
    icons = {"qfx-yoga": "💻", "qfx-pixel": "📱", "qfx-pavilion": "🛰️", "g6pro": "🖥️"}
    for n in nodes:
        nid = n.get("id", "")
        conn = n.get("connectivity", n.get("status", "OFFLINE"))
        ident = n.get("identity", "UNVERIFIED")
        hw_int = n.get("hardware_integrity", "UNVERIFIED")
        authz = n.get("authorization", "RESTRICTED")
        trust = n.get("trust", "QUARANTINED")
        ip = n.get("ip", "")
        name = n.get("name", "")
        role = n.get("role", "")
        hw_trust = n.get("hardware_trust", "")
        icon = icons.get(nid, "🖥️")

        # Primary indicator never shows green for a QUARANTINED node, even if ONLINE
        if trust == "QUARANTINED":
            dot_col = "var(--yellow)"
        elif conn == "ONLINE" and trust == "TRUSTED":
            dot_col = "var(--green)"
        else:
            dot_col = "var(--text-muted)"

        c_fg, c_bg = _pill_style("conn", conn)
        i_fg, i_bg = _pill_style("id", ident)
        h_fg, h_bg = _pill_style("hw", hw_int)
        a_fg, a_bg = _pill_style("auth", authz)
        t_fg, t_bg = _pill_style("trust", trust)
        pill_css = "font-size:0.60rem; font-weight:700; padding:2px 6px; border-radius:4px; font-family:'JetBrains Mono',monospace;"

        html_out += f"""
        <div class="node-card">
          <div class="node-icon">{icon}</div>
          <div class="node-info" style="flex:1;">
            <div style="display:flex; align-items:center; justify-content:space-between; gap:6px; flex-wrap:wrap; margin-bottom:4px;">
              <div class="node-name" style="margin:0;">{name}</div>
              <div style="display:flex; gap:4px; flex-wrap:wrap;">
                <span style="{pill_css} color:{c_fg}; background:{c_bg};" title="Network Connectivity">CONN:{conn}</span>
                <span style="{pill_css} color:{i_fg}; background:{i_bg};" title="Tailscale Enrolled Key Match (does not imply hardware attestation)">KEY-ID:{ident}</span>
                <span style="{pill_css} color:{h_fg}; background:{h_bg};" title="Hardware Integrity Attestation">HW:{hw_int}</span>
                <span style="{pill_css} color:{a_fg}; background:{a_bg};" title="QuantumFlex Authorization">AUTH:{authz}</span>
                <span style="{pill_css} color:{t_fg}; background:{t_bg};" title="Zero-Trust Posture">TRUST:{trust}</span>
              </div>
            </div>
            <div class="node-detail" style="margin-bottom:2px;"><span style="color:var(--accent);">{ip}</span> · {role}</div>
            <div class="node-detail" style="color:var(--text-muted); font-size:0.65rem;">Attestation: {hw_trust}</div>
          </div>
          <div class="node-status-dot" style="background:{dot_col}; box-shadow: 0 0 8px {dot_col};"></div>
        </div>"""
    return html_out


@app.get("/api/mesh/nodes")
async def api_mesh_nodes():
    return {"nodes": get_live_mesh_nodes()}


@app.get("/api/v1/infrastructure/status")
async def api_infrastructure_status():
    """Unified ecosystem health report for QuantumFlex Foundation v1.0."""
    from src.infrastructure_status import get_unified_infrastructure_report
    return get_unified_infrastructure_report()


@app.get("/api/v1/commercial/status")
async def api_commercial_status():
    """Live revenue, MRR, ARR, and subscriber metrics from SQLite WAL commercial engine."""
    import dataclasses
    from src.commercial_engine import CommercialEngine
    from src.quantumflex_revenue_engine import QuantumFlexRevenueEngine
    engine = CommercialEngine()
    summary = engine.get_revenue_summary()
    rev_hq = QuantumFlexRevenueEngine()
    hq_status = rev_hq.get_financial_hq_status()
    return {
        "total_collected_revenue_usd": summary.total_collected_revenue_usd,
        "mrr_usd": summary.mrr_usd,
        "arr_usd": summary.arr_usd,
        "total_customers": summary.total_customers,
        "active_subscriptions": summary.active_subscriptions,
        "cancelled_subscriptions": summary.cancelled_subscriptions,
        "past_due_subscriptions": summary.past_due_subscriptions,
        "successful_payments_count": summary.successful_payments_count,
        "failed_payments_count": summary.failed_payments_count,
        "plans": {
            "STARTER": {"price_usd": 29.0, "billing": "monthly"},
            "PROFESSIONAL": {"price_usd": 99.0, "billing": "monthly"},
            "ENTERPRISE": {"price_usd": 299.0, "billing": "monthly"},
        },
        "revenue_mission_500k": dataclasses.asdict(hq_status),
    }


@app.get("/api/v1/revenue/hq")
async def api_revenue_hq():
    """QuantumFlex $500,000 Revenue Mission Financial HQ endpoint (QF-REVENUE-500K-001)."""
    import dataclasses
    from src.quantumflex_revenue_engine import QuantumFlexRevenueEngine
    rev_hq = QuantumFlexRevenueEngine()
    st = rev_hq.get_financial_hq_status()
    payload = dataclasses.asdict(st)
    payload["ascii_hq_box"] = rev_hq.render_financial_hq_ascii()
    return payload


@app.get("/api/v1/settlement/arc-sandbox/status")
async def api_arc_sandbox_status():
    """Read-only bridge to Circle W3S ARC-TESTNET sandbox wallets and persisted settlement intents."""
    import sqlite3
    from pathlib import Path
    from api_node.circle_sandbox_transport import ARC_TESTNET_CHAIN_ID, micro_usdc_to_decimal_string
    from src.infrastructure_status import check_circle_status

    qf_dir = Path.home() / ".config" / "qf"
    setup_file = qf_dir / "circle_sandbox_setup.json"
    intents_db = qf_dir / "circle_sandbox_intents.sqlite3"

    setup_data = {}
    if setup_file.exists():
        try:
            setup_data = json.loads(setup_file.read_text(encoding="utf-8"))
        except Exception:
            setup_data = {}

    intents = []
    if intents_db.exists():
        try:
            con = sqlite3.connect(str(intents_db), timeout=2)
            rows = con.execute(
                "SELECT intent_key, status, amount_micro_usdc, recipient, gateway_tx_id, tx_hash, failure_reason "
                "FROM settlement_idempotency_keys ORDER BY created_at"
            ).fetchall()
            con.close()
            for ik, st, amt, to, gid, txh, reason in rows:
                intents.append({
                    "intent_key": ik,
                    "status": st,
                    "amount_usdc": micro_usdc_to_decimal_string(int(amt)),
                    "amount_micro_usdc": int(amt),
                    "recipient": to,
                    "gateway_tx_id": gid,
                    "tx_hash": txh,
                    "failure_reason": reason,
                })
        except Exception:
            pass

    return {
        "chain": "ARC-TESTNET",
        "chain_id": ARC_TESTNET_CHAIN_ID,
        "circle_status": check_circle_status(),
        "wallets_provisioned": {
            "source_wallet_id": setup_data.get("arc_testnet_wallet_id"),
            "source_wallet_address": setup_data.get("arc_testnet_wallet_address"),
            "recipient_wallet": setup_data.get("wallet::qfx-arc-recipient"),
            "usdc_erc20_token_id": setup_data.get("arc_testnet_usdc_erc20_token_id"),
        },
        "persisted_intents_count": len(intents),
        "persisted_intents": intents,
        "production_live_transfer_gate": "DENIED",
    }


@app.get("/api/v1/bridges/status")
async def api_bridges_status():
    """Unified cross-node and subsystem bridge status across QuantumFlex."""
    import dataclasses
    from mcp_layer.mesh_discovery import MeshDiscoveryEngine
    from src.infrastructure_status import (
        check_athena_status,
        check_circle_status,
        check_foundry_status,
        check_kafka_mesh_status,
    )

    eng = MeshDiscoveryEngine(timeout_sec=1.5)
    mesh_snap = await eng.scan_mesh()
    return {
        "mesh_discovery": dataclasses.asdict(mesh_snap),
        "kafka_stream_bridge": check_kafka_mesh_status(),
        "circle_arc_sandbox_bridge": check_circle_status(),
        "athena_rag_bridge": check_athena_status(),
        "formal_verification_bridge": check_foundry_status(),
        "production_live_transfer_gate": "DENIED",
    }




@app.get("/api/telemetry")
async def get_telemetry():
    drive   = get_sentinel_drive()
    athena  = await probe_athena()
    ollama  = await probe_ollama()
    history = get_pg_history(10)
    throttle = get_throttle_events(5)
    sentinel = get_sentinel_history(10)
    integrity = get_integrity_status()
    inv_data = None
    if evaluate_all_invariants:
        try:
            inv_data = evaluate_all_invariants(evaluator="amara_dashboard_api")
        except Exception:
            pass
    return {
        "invariant":         inv_data,
        "drive":             drive,
        "integrity":         integrity,
        "athena":            athena,
        "ollama":            ollama,
        "telemetry_history": history,
        "throttle_events":   throttle,
        "sentinel_history":  sentinel,
        "timestamp":         datetime.now().isoformat(),
    }


@app.post("/api/query")
async def proxy_query(request: Request):
    """Proxy a RAG query to Athena from the dashboard."""
    data = await request.json()
    try:
        async with httpx.AsyncClient(timeout=120.0) as c:
            r = await c.post(f"{ATHENA_URL}/query", json=data)
            return r.json()
    except Exception as e:
        return JSONResponse(status_code=503, content={"error": str(e)})


@app.post("/api/threat_flag")
async def toggle_threat(request: Request, x_api_key: str = Header(None)):
    """Interactive Kill Switch. Requires strict API Key auth."""
    check_dashboard_api_key(x_api_key)
    
    data = await request.json()
    algorithm = data.get("algorithm", "ML-KEM-768")
    status = data.get("status", "TOXIC")

    # Update local bundle data via sentinel function. The Rego policy and
    # sentinel.py's own hardstop path both key off "ML_KEM_COMPROMISED" (bool),
    # not the raw algorithm name/status string the UI sends.
    update_opa_threat_flag("ML_KEM_COMPROMISED", status == "TOXIC")
    
    await manager.broadcast({
        "type": "THREAT_FLAG",
        "algorithm": algorithm,
        "status": status,
        "timestamp": datetime.now().isoformat()
    })
    return {"success": True, "message": f"Threat flag {status} applied to {algorithm}"}


@app.post("/api/internal/webhook_transition")
async def webhook_transition(request: Request, x_api_key: str = Header(None)):
    """Internal webhook called by immune_daemon in the background thread."""
    check_dashboard_api_key(x_api_key)
    data = await request.json()
    data["type"] = "TRANSITION"
    await manager.broadcast(data)
    return {"success": True}

@app.get("/manifest.json")
async def get_manifest():
    manifest_path = Path(__file__).parent / "manifest.json"
    if manifest_path.exists():
        with open(manifest_path, "r", encoding="utf-8") as f:
            return JSONResponse(json.load(f))
    return JSONResponse(status_code=404, content={"error": "Manifest not found"})

@app.post("/api/mobile/action")
async def mobile_action(request: Request, x_api_key: str = Header(None)):
    check_dashboard_api_key(x_api_key)
    
    data = await request.json()
    action = data.get("action")
    import sys
    try:
        if action == "backup":
            script = Path(__file__).parent.parent / "tools" / "secure_host_vault.py"
            subprocess.Popen([sys.executable, str(script)], creationflags=0x00000008 | 0x00000200 if sys.platform == "win32" else 0)
            return {"success": True, "message": "Host Vault Backup Initiated"}
        elif action == "rotate":
            script = Path(__file__).parent.parent / "tools" / "rotate_credentials.py"
            subprocess.Popen([sys.executable, str(script), "--rotate"], creationflags=0x00000008 | 0x00000200 if sys.platform == "win32" else 0)
            return {"success": True, "message": "Credential Rotation Initiated"}
        elif action == "directive":
            directive = data.get("directive", "")
            script = Path(__file__).parent.parent / "mcp_layer" / "controller.py"
            subprocess.Popen([sys.executable, str(script), directive], creationflags=0x00000008 | 0x00000200 if sys.platform == "win32" else 0)
            return {"success": True, "message": f"Directive Dispatched: {directive}"}
        elif action == "cli":
            command = data.get("command", "").strip()
            ALLOWED_CLI = {
                "status": ["status"],
                "health": ["health"],
                "vitals": ["vitals"],
                "invariant": ["invariant"],
                "wealth": ["wealth"],
                "pqc": ["pqc"],
            }
            if command not in ALLOWED_CLI:
                return JSONResponse(
                    status_code=400, 
                    content={"error": f"Command not permitted. Allowed operations: {sorted(list(ALLOWED_CLI.keys()))}"}
                )
            try:
                cmd_args = [sys.executable, "qflex.py"] + ALLOWED_CLI[command]
                res = subprocess.run(
                    cmd_args,
                    shell=False,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    cwd=str(Path(__file__).parent.parent)
                )
                output = res.stdout if res.returncode == 0 else res.stderr
                return {"success": True, "output": output}
            except Exception as e:
                return JSONResponse(status_code=500, content={"error": str(e)})
        else:
            return JSONResponse(status_code=400, content={"error": "Unknown action"})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


# ── A.T.H.E.N.A. Continuous Ingestion Pipeline ────────────────────────────────

class DocumentChunk(BaseModel):
    chunk_id: str
    payload: str
    metadata: dict

async def process_and_shard_vector(chunk: DocumentChunk):
    if not embedding_engine or not PG_AVAILABLE:
        print("[ATHENA] Ingestion failed: engine or DB unavailable.")
        return
        
    try:
        # 1. Local inference call to generate vector embedding
        vector = embedding_engine.encode(chunk.payload).tolist()
        
        # 2. Compute Golden Ratio Modulus 8 Shard
        hash_int = int(chunk.chunk_id, 16)
        phi = 0.6180339887
        shard_index = int(8 * ((hash_int * phi) % 1))
        
        # 3. Direct bare-metal upsert to the specific sharded PostgreSQL table
        table_name = f"edge_ingest_queue.vector_shard_{shard_index}"
        
        conn = psycopg2.connect(**PG_CONFIG)
        cur = conn.cursor()
        cur.execute(
            f"INSERT INTO {table_name} (id, embedding, content, meta) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (chunk.chunk_id, vector, chunk.payload, json.dumps(chunk.metadata))
        )
        conn.commit()
        cur.close()
        conn.close()
        print(f"[ATHENA] Sharded chunk {chunk.chunk_id[:8]}... to {table_name}")
    except Exception as e:
        print(f"[ATHENA] Ingestion Error: {e}")

@app.post("/v1/athena/ingest", status_code=202)
async def ingest_buffer(chunk: DocumentChunk, background_tasks: BackgroundTasks, x_api_key: str = Header(None)):
    """Zero-lock async endpoint for Alpine quarantine chamber telemetry."""
    check_dashboard_api_key(x_api_key)
    background_tasks.add_task(process_and_shard_vector, chunk)
    return {"status": "queued", "chunk_id": chunk.chunk_id}


# ── Premium HTML dashboard ────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def index():
    mesh_nodes = get_live_mesh_nodes()
    mesh_nodes_html = generate_mesh_nodes_html(mesh_nodes)
    drive_data = get_sentinel_drive()
    athena     = await probe_athena()
    ollama     = await probe_ollama()
    history    = get_pg_history(8)
    throttle   = get_throttle_events(5)
    sentinel   = get_sentinel_history(8)
    integrity  = get_integrity_status()

    try:
        from src.quantumflex_revenue_engine import QuantumFlexRevenueEngine
        _rev_engine = QuantumFlexRevenueEngine()
        _hq_status = _rev_engine.get_financial_hq_status()
        financial_hq_ascii = _rev_engine.render_financial_hq_ascii()
        financial_channels_rows = "".join(
            f"<tr><td>{ch['label']}</td><td>${ch['target_usd']:,.2f}</td>"
            f"<td style='color:var(--green)'>${ch['verified_revenue_usd']:,.2f}</td>"
            f"<td>${ch['remaining_usd']:,.2f}</td>"
            f"<td>{ch['completion_pct']:.2f}%</td></tr>"
            for ch in _hq_status.channels.values()
        )
    except Exception as _exc:
        financial_hq_ascii = f"Financial HQ Error: {_exc}"
        financial_channels_rows = ""

    inv_data = None
    if evaluate_all_invariants:
        try:
            inv_data = evaluate_all_invariants(evaluator="amara_dashboard_hud")
        except Exception:
            pass
    inv_overall = inv_data.get("overall_verdict", "UNKNOWN") if inv_data else "UNKNOWN"
    inv_col = "var(--green)" if inv_overall == "ADMIT" else "var(--red)"
    inv_evals = inv_data.get("evaluations", {}) if inv_data else {}
    mem_ev = inv_evals.get("digital_memory", {})
    tpm_ev = inv_evals.get("tpm_anchor", {})
    wat_ev = inv_evals.get("physical_water", {})

    # Extract live metrics from the unified state-bus
    drive_score = float(drive_data.get("drive_score", 0) or 0)
    iowait   = f"{float(drive_data.get('io_wait', 0) or 0):.2f}"
    ram_mb   = f"{float(drive_data.get('mem_usage', 0) or 0):.1f}"
    cpu_pct  = f"{float(drive_data.get('cpu_usage', 0) or 0):.2f}"
    hash_pen = float(drive_data.get("hash_penalty", 0) or 0)
    status   = drive_data.get("status", "UNKNOWN")
    lockout  = integrity.get("lockout_status", False)
    ts       = str(drive_data.get("timestamp", datetime.now().isoformat()))

    # Confidence = inverse of drive relative to tolerance (1500)
    conf     = max(0, min(1.0, 1.0 - (drive_score / 1500.0)))
    alerts   = []
    if lockout is True:
        alerts.append("LOCKOUT ACTIVE: Integrity registry breach detected")
    elif lockout is None:
        alerts.append("INTEGRITY UNVERIFIED: Database offline -- lockout status unknown")
    if hash_pen > 0:
        alerts.append(f"HASH MISMATCH: Cryptographic penalty {hash_pen}")
    if drive_score > 1125:
        alerts.append(f"DRIVE WARNING: D={drive_score:.1f} approaching tolerance")

    athena_status = athena.get("status", "OFFLINE")
    athena_vecs   = athena.get("vector_count", "—")
    ollama_status = ollama.get("status", "OFFLINE")
    ollama_models = ", ".join(ollama.get("models", [])) or "none"

    status_color = {
        "OPTIMAL":  "#00ff88",
        "WARNING":  "#ffcc00",
        "CRITICAL": "#ff4444",
    }.get(status, "#888888")

    athena_color = "#00ff88" if athena_status == "ONLINE" else "#ff4444"
    ollama_color = "#00ff88" if ollama_status == "ONLINE" else "#ff4444"

    # Build telemetry history rows
    history_rows = ""
    for row in history:
        s = row.get("status", "")
        sc = {"OPTIMAL": "#00ff88", "WARNING": "#ffcc00", "CRITICAL": "#ff4444"}.get(s, "#888")
        ts_short = str(row.get("timestamp", ""))[:19]
        history_rows += f"""
        <tr>
          <td>{ts_short}</td>
          <td>{row.get('iowait_pct', '—')}%</td>
          <td>{row.get('ram_used_pct', '—')}%</td>
          <td>{row.get('swap_used_mb', '—')} MB</td>
          <td>{row.get('cpu_load_1m', '—')}</td>
          <td style="color:{sc};font-weight:bold">{s}</td>
        </tr>"""

    # Build throttle events
    throttle_rows = ""
    for ev in throttle:
        ts_short = str(ev.get("timestamp", ""))[:19]
        action_color = "#ff4444" if ev.get("action") == "pause" else "#00ff88"
        throttle_rows += f"""
        <tr>
          <td>{ts_short}</td>
          <td>{ev.get('trigger_metric', '—')}</td>
          <td>{ev.get('trigger_value', '—')}</td>
          <td>{ev.get('threshold', '—')}</td>
          <td style="color:{action_color};font-weight:bold">{ev.get('action','—').upper()}</td>
          <td>{ev.get('result', '—')[:40]}</td>
        </tr>"""

    alerts_html = ""
    for a in alerts:
        alerts_html += f'<div class="alert-item">{a}</div>'
    if not alerts_html:
        alerts_html = '<div class="alert-item ok">No active alerts</div>'

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no"/>
  <meta name="description" content="A.M.A.R.A. Quantum Flex Infrastructure Dashboard — Live node telemetry and RAG interface"/>
  <meta name="theme-color" content="#00e5ff"/>
  <meta name="apple-mobile-web-app-capable" content="yes"/>
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"/>
  <link rel="manifest" href="/manifest.json"/>
  <title>A.M.A.R.A. | Quantum Flex</title>
  <link rel="preconnect" href="https://fonts.googleapis.com"/>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;600;700&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet"/>
  <style>
    :root {{
      --bg-primary:   #080c14;
      --bg-card:      #0d1422;
      --bg-card2:     #111927;
      --accent:       #00e5ff;
      --accent2:      #7c3aed;
      --green:        #00ff88;
      --yellow:       #ffcc00;
      --red:          #ff4444;
      --text:         #e2e8f0;
      --text-muted:   #64748b;
      --border:       #1e2d40;
      --glow:         0 0 20px rgba(0,229,255,0.15);
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: 'Inter', sans-serif;
      background: var(--bg-primary);
      color: var(--text);
      min-height: 100vh;
      overflow-x: hidden;
    }}
    /* Animated background grid */
    body::before {{
      content: '';
      position: fixed;
      inset: 0;
      background-image:
        radial-gradient(circle at 15% 50%, rgba(0, 229, 255, 0.08) 0%, transparent 50%),
        radial-gradient(circle at 85% 30%, rgba(124, 58, 237, 0.08) 0%, transparent 50%),
        linear-gradient(rgba(0,229,255,0.03) 1px, transparent 1px),
        linear-gradient(90deg, rgba(0,229,255,0.03) 1px, transparent 1px);
      background-size: 100% 100%, 100% 100%, 40px 40px, 40px 40px;
      pointer-events: none;
      z-index: 0;
    }}
    .container {{ position: relative; z-index: 1; max-width: 1400px; margin: 0 auto; padding: 24px; }}
    
    /* Glassmorphism Classes */
    .glass-panel {{
      background: rgba(13, 20, 34, 0.6);
      backdrop-filter: blur(12px);
      -webkit-backdrop-filter: blur(12px);
      border: 1px solid rgba(255, 255, 255, 0.05);
      border-radius: 16px;
      box-shadow: 0 4px 30px rgba(0, 0, 0, 0.1);
    }}

    /* Header */
    .header {{
      display: flex; align-items: center; justify-content: space-between;
      margin-bottom: 32px; padding: 24px 32px;
      background: linear-gradient(135deg, rgba(0,229,255,0.08), rgba(124,58,237,0.08));
      backdrop-filter: blur(16px);
      border: 1px solid rgba(255,255,255,0.08);
      border-radius: 16px;
      box-shadow: var(--glow);
    }}
    .header-left h1 {{
      font-size: 1.8rem; font-weight: 700; letter-spacing: -0.02em;
      background: linear-gradient(135deg, var(--accent), var(--accent2));
      -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    }}
    .header-left .subtitle {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.75rem; color: var(--text-muted); margin-top: 4px;
    }}
    .header-right .last-sync {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.7rem; color: var(--text-muted); text-align: right;
    }}
    .live-dot {{
      display: inline-block; width: 8px; height: 8px;
      background: var(--green); border-radius: 50%;
      margin-right: 6px;
      animation: pulse 2s infinite;
    }}
    @keyframes pulse {{
      0%, 100% {{ opacity: 1; box-shadow: 0 0 0 0 rgba(0,255,136,0.4); }}
      50% {{ opacity: 0.8; box-shadow: 0 0 0 6px rgba(0,255,136,0); }}
    }}

    /* Status banner */
    .status-banner {{
      display: flex; align-items: center; justify-content: space-between;
      padding: 20px 32px; margin-bottom: 24px;
      border-radius: 12px; border: 1px solid var(--border);
      background: var(--bg-card);
    }}
    .status-main {{
      display: flex; align-items: center; gap: 16px;
    }}
    .status-badge {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 1.1rem; font-weight: 700;
      padding: 8px 20px; border-radius: 8px;
      border: 1px solid currentColor;
    }}
    .confidence-bar-wrap {{ flex: 1; max-width: 300px; }}
    .confidence-label {{
      font-size: 0.75rem; color: var(--text-muted);
      margin-bottom: 6px; font-family: 'JetBrains Mono', monospace;
    }}
    .confidence-bar {{
      height: 8px; background: #1e2d40; border-radius: 4px; overflow: hidden;
    }}
    .confidence-fill {{
      height: 100%;
      background: linear-gradient(90deg, var(--accent2), var(--accent));
      border-radius: 4px;
      transition: width 1s ease;
    }}

    /* Metric cards grid */
    .metrics-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 16px; margin-bottom: 24px;
    }}
    .metric-card {{
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: 12px; padding: 20px;
      transition: transform 0.2s, box-shadow 0.2s;
      position: relative; overflow: hidden;
    }}
    .metric-card::before {{
      content: ''; position: absolute;
      top: 0; left: 0; right: 0; height: 2px;
      background: linear-gradient(90deg, var(--accent), var(--accent2));
    }}
    .metric-card:hover {{
      transform: translateY(-2px);
      box-shadow: 0 8px 32px rgba(0,229,255,0.1);
    }}
    .metric-label {{
      font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.1em;
      color: var(--text-muted); margin-bottom: 8px;
    }}
    .metric-value {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 2rem; font-weight: 700;
      background: linear-gradient(135deg, #fff, var(--accent));
      -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    }}
    .metric-unit {{
      font-size: 0.8rem; color: var(--text-muted);
      font-family: 'JetBrains Mono', monospace;
    }}

    /* Node status row */
    .nodes-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
      gap: 16px; margin-bottom: 24px;
    }}
    .node-card {{
      background: var(--bg-card); border: 1px solid var(--border);
      border-radius: 12px; padding: 18px;
      display: flex; align-items: center; gap: 14px;
    }}
    .node-icon {{
      width: 40px; height: 40px; border-radius: 10px;
      display: flex; align-items: center; justify-content: center;
      font-size: 1.2rem;
      background: rgba(0,229,255,0.1);
    }}
    .node-info .node-name {{
      font-weight: 600; font-size: 0.9rem; margin-bottom: 4px;
    }}
    .node-info .node-detail {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.7rem; color: var(--text-muted);
    }}
    .node-status-dot {{
      margin-left: auto; width: 10px; height: 10px;
      border-radius: 50%;
    }}

    /* Tables */
    .section-header {{
      font-size: 0.75rem; text-transform: uppercase;
      letter-spacing: 0.12em; color: var(--text-muted);
      margin-bottom: 12px; font-weight: 600;
    }}
    .card {{
      background: var(--bg-card); border: 1px solid var(--border);
      border-radius: 12px; padding: 20px; margin-bottom: 20px;
    }}
    table {{ width: 100%; border-collapse: collapse; }}
    th {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.65rem; text-transform: uppercase;
      letter-spacing: 0.08em; color: var(--text-muted);
      padding: 8px 12px; text-align: left;
      border-bottom: 1px solid var(--border);
    }}
    td {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.75rem; padding: 10px 12px;
      border-bottom: 1px solid rgba(30,45,64,0.6);
      color: var(--text);
    }}
    tr:last-child td {{ border-bottom: none; }}
    tr:hover td {{ background: rgba(0,229,255,0.03); }}

    /* Alerts */
    .alerts-box {{ margin-bottom: 20px; }}
    .alert-item {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.75rem; padding: 10px 14px;
      margin-bottom: 6px; border-radius: 8px;
      border-left: 3px solid var(--red);
      background: rgba(255,68,68,0.07);
      color: #fca5a5;
    }}
    .alert-item.ok {{
      border-left-color: var(--green);
      background: rgba(0,255,136,0.05);
      color: var(--green);
    }}

    /* RAG query box */
    .query-box {{
      background: rgba(13, 20, 34, 0.6); backdrop-filter: blur(12px); 
      border: 1px solid rgba(255,255,255,0.05);
      border-radius: 16px; padding: 20px; margin-bottom: 20px;
    }}
    .query-input-row {{
      display: flex; gap: 12px; margin-top: 12px;
    }}
    #rag-input {{
      flex: 1; background: rgba(17, 25, 39, 0.8);
      border: 1px solid rgba(255,255,255,0.1); border-radius: 8px;
      padding: 12px 16px; color: var(--text);
      font-family: 'JetBrains Mono', monospace; font-size: 0.85rem;
      outline: none; transition: border-color 0.2s;
    }}
    #rag-input:focus {{ border-color: var(--accent); }}
    .btn-premium {{
      padding: 12px 24px; border-radius: 8px; border: none; cursor: pointer;
      background: linear-gradient(135deg, var(--accent2), var(--accent));
      color: #fff; font-weight: 600; font-size: 0.85rem;
      transition: all 0.2s; box-shadow: 0 4px 15px rgba(0,229,255,0.2);
    }}
    .btn-premium:hover {{ opacity: 0.9; transform: translateY(-1px); }}
    .btn-premium:disabled {{ opacity: 0.5; cursor: not-allowed; }}
    .btn-danger {{
      background: linear-gradient(135deg, #ff4444, #cc0000);
      box-shadow: 0 4px 15px rgba(255,68,68,0.2);
    }}
    #rag-output {{
      margin-top: 14px; padding: 14px;
      background: rgba(8, 12, 20, 0.8); border-radius: 8px;
      font-family: 'JetBrains Mono', monospace; font-size: 0.8rem;
      color: var(--green); min-height: 60px; white-space: pre-wrap;
      display: none; border: 1px solid rgba(255,255,255,0.05);
    }}

    /* Pulse Animation for active tunnels */
    .pulse-tunnel {{
      animation: tunnel-pulse 2s cubic-bezier(0.4, 0, 0.6, 1) infinite;
    }}
    @keyframes tunnel-pulse {{
      0%, 100% {{ opacity: 1; text-shadow: 0 0 10px var(--accent); }}
      50% {{ opacity: 0.5; text-shadow: none; }}
    }}

    /* Immune Control Panel */
    .immune-panel {{
      display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 24px;
    }}
    .immune-card {{
      padding: 24px; display: flex; flex-direction: column; gap: 16px;
    }}
    .immune-data-row {{
      display: flex; justify-content: space-between; align-items: center;
      padding: 12px; background: rgba(0,0,0,0.2); border-radius: 8px;
      border: 1px solid rgba(255,255,255,0.02);
    }}
    .immune-val {{ font-family: 'JetBrains Mono', monospace; font-size: 1.1rem; font-weight: 700; color: var(--accent); }}
    .threat-input {{ width: 100%; margin-bottom: 12px; }}

    /* Two-column layout */
    .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }}
    @media (max-width: 900px) {{ .two-col, .immune-panel {{ grid-template-columns: 1fr; }} }}

    .footer {{
      text-align: center; padding: 24px;
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.65rem; color: var(--text-muted);
      border-top: 1px solid var(--border); margin-top: 12px;
    }}
  </style>
</head>
<body>
<div class="container">

  <!-- Header -->
  <div class="header">
    <div class="header-left">
      <h1>A.M.A.R.A. Intelligence Sync</h1>
      <div class="subtitle">Quantum Flex / Ghost Node Telemetry — USERNAME</div>
    </div>
    <div class="header-right">
      <div class="last-sync"><span class="live-dot"></span>LIVE</div>
      <div class="last-sync" style="margin-top:4px">Last sync: {ts[:19]}</div>
      <div class="last-sync" style="margin-top:4px">Substrate: Ubuntu 26.04 LTS · AMD Ryzen AI 5 340</div>
    </div>
  </div>

  <!-- Status Banner -->
  <div class="status-banner">
    <div class="status-main">
      <div class="status-badge" style="color:{status_color};border-color:{status_color}">
        {status}
      </div>
      <div>
        <div style="font-size:0.8rem;color:var(--text-muted)">System Decision Gate</div>
        <div style="font-family:'JetBrains Mono',monospace;font-size:0.85rem;margin-top:2px">
          Confidence: <span style="color:{status_color}">{conf:.2f}</span>
        </div>
      </div>
    </div>
    <div class="confidence-bar-wrap">
      <div class="confidence-label">CONFIDENCE SCORE — {conf*100:.0f}%</div>
      <div class="confidence-bar">
        <div class="confidence-fill" style="width:{conf*100:.0f}%"></div>
      </div>
    </div>
  </div>

  <!-- Live Metrics -->
  <p class="section-header">Euclidean Drive Telemetry (Unified State-Bus)</p>
  <div class="metrics-grid">
    <div class="metric-card glass-panel">
      <div class="metric-label">Euclidean Drive (D)</div>
      <div class="metric-value">{drive_score:.1f}</div>
      <div class="metric-unit">tolerance: 1500.0</div>
    </div>
    <div class="metric-card glass-panel">
      <div class="metric-label">V1 · RAM Usage</div>
      <div class="metric-value">{ram_mb}</div>
      <div class="metric-unit">MB (cgroup limit: 2 GiB)</div>
    </div>
    <div class="metric-card glass-panel">
      <div class="metric-label">V2 · CPU Load</div>
      <div class="metric-value">{cpu_pct}</div>
      <div class="metric-unit">% utilization</div>
    </div>
    <div class="metric-card glass-panel">
      <div class="metric-label">V3 · I/O Wait</div>
      <div class="metric-value">{iowait}</div>
      <div class="metric-unit">% — disk pressure</div>
    </div>
    <div class="metric-card glass-panel">
      <div class="metric-label">V4 · Hash Integrity</div>
      <div class="metric-value" style="color:{'var(--green)' if hash_pen == 0 else 'var(--red)'}">{"VALID" if hash_pen == 0 else "BREACH"}</div>
      <div class="metric-unit">penalty: {hash_pen:.0f}</div>
    </div>
  </div>

  <!-- Universal Invariant Gate (R >= O) -->
  <p class="section-header">Universal Invariant Gate (R &ge; O Solvency)</p>
  <div class="immune-panel">
    <div class="immune-card glass-panel">
      <div style="display:flex; justify-content:space-between; align-items:center;">
        <h3 style="color:var(--accent); font-size:1rem;">Stratum 0 Solvency Gate</h3>
        <span style="font-family:'JetBrains Mono',monospace; font-weight:bold; color:{inv_col}; font-size:1rem;">[{inv_overall}]</span>
      </div>
      <p style="font-size:0.75rem; color:var(--text-muted); margin-bottom: 8px;">Fail-secure physical and digital solvency verification (OPA :8181).</p>
      <div class="immune-data-row">
        <span>Digital RAM Solvency (R &ge; O)</span>
        <span class="immune-val" style="color:{'var(--green)' if mem_ev.get('allowed') else 'var(--red)'}; font-size:0.9rem;">{mem_ev.get('verdict', 'N/A')}</span>
      </div>
      <div class="immune-data-row">
        <span>Pluton TPM 2.0 Anchor (0x1c00010)</span>
        <span class="immune-val" style="color:{'var(--green)' if tpm_ev.get('allowed') else 'var(--red)'}; font-size:0.9rem;">{tpm_ev.get('verdict', 'N/A')}</span>
      </div>
      <div class="immune-data-row">
        <span>FinallyFungus Water Reservoir</span>
        <span class="immune-val" style="color:{'var(--green)' if wat_ev.get('allowed') else 'var(--red)'}; font-size:0.9rem;">{wat_ev.get('verdict', 'N/A')}</span>
      </div>
    </div>
    
    <div class="immune-card glass-panel">
      <h3 style="color:var(--accent); font-size:1rem;">Invariant Audit Vitals</h3>
      <p style="font-size:0.75rem; color:var(--text-muted); margin-bottom: 8px;">Live cryptographic anchor & operational reserve balances.</p>
      <div class="immune-data-row">
        <span>TPM Root Tip</span>
        <span style="font-family:'JetBrains Mono',monospace; font-size:0.7rem; color:var(--accent);">{str(tpm_ev.get('payload', {}).get('reserve_measured', 'N/A'))[:16]}...</span>
      </div>
      <div class="immune-data-row">
        <span>Physical Water Balance</span>
        <span style="font-family:'JetBrains Mono',monospace; font-size:0.85rem; color:var(--green);">{wat_ev.get('payload', {}).get('reserve_measured', 0)} gal (Claims: {wat_ev.get('payload', {}).get('units_claimed', 0)} gal)</span>
      </div>
      <div class="immune-data-row">
        <span>Freshness SLA Window</span>
        <span style="font-family:'JetBrains Mono',monospace; font-size:0.85rem; color:var(--accent);">60s Fail-Secure</span>
      </div>
    </div>
  </div>

  <!-- Immune C2 Panel -->
  <p class="section-header">Quantum Flex Immune Engine (C2)</p>
  <div class="immune-panel">
    <div class="immune-card glass-panel">
      <h3 style="color:var(--accent); font-size:1rem;">Biological Cell Monitor</h3>
      <p style="font-size:0.75rem; color:var(--text-muted); margin-bottom: 8px;">Real-time autonomic cryptographic state tracking.</p>
      <div class="immune-data-row">
        <span>Active KEM Tunnel</span>
        <span class="immune-val pulse-tunnel" id="active-kem-display">ML-KEM-768</span>
      </div>
      <div class="immune-data-row">
        <span>Active Signature</span>
        <span class="immune-val" id="active-sig-display">ML-DSA-65</span>
      </div>
      <div class="immune-data-row">
        <span>OPA Sidecar Polling</span>
        <span class="immune-val" style="color:var(--green)">500ms</span>
      </div>
    </div>
    
    <div class="immune-card glass-panel">
      <h3 style="color:#ff4444; font-size:1rem;">Threat Injector</h3>
      <p style="font-size:0.75rem; color:var(--text-muted); margin-bottom: 8px;">Zero-Trust authenticated kill-switch simulation.</p>
      <input type="password" id="api-key-input" class="threat-input" placeholder="Enter DASHBOARD_API_KEY..." style="background:rgba(0,0,0,0.3); border:1px solid rgba(255,255,255,0.1); color:#fff; padding:10px; border-radius:6px; font-family:'JetBrains Mono', monospace;" />
      <div style="display:flex; gap:12px; margin-top: auto;">
        <button class="btn-premium btn-danger" style="flex:1;" onclick="injectThreat('ML-KEM-768', 'TOXIC')">Poison ML-KEM-768</button>
        <button class="btn-premium" style="flex:1; background:var(--border);" onclick="injectThreat('ML-KEM-768', 'COMPLIANT')">Clear Toxin</button>
      </div>
      <div id="threat-response" style="font-size:0.75rem; font-family:'JetBrains Mono', monospace; margin-top:8px; color:var(--green); display:none;"></div>
    </div>
  </div>

  </div>

  <!-- QuantumFlex Financial HQ ($500,000 Revenue Mission) -->
  <p class="section-header">QuantumFlex Financial HQ ($500,000 Revenue Mission · QF-REVENUE-500K-001)</p>
  <div class="immune-panel">
    <div class="immune-card glass-panel">
      <pre id="financial-hq-ascii" style="font-family:'JetBrains Mono',monospace; font-size:0.78rem; line-height:1.35; color:var(--green); background:rgba(8,12,20,0.85); padding:16px; border-radius:8px; border:1px solid rgba(0,255,136,0.2); overflow-x:auto;">{financial_hq_ascii}</pre>
    </div>
    <div class="immune-card glass-panel">
      <h3 style="color:var(--accent); font-size:1rem;">5 Commercial Revenue Channels ($500,000.00 Objective)</h3>
      <p style="font-size:0.75rem; color:var(--text-muted); margin-bottom:8px;">Independently verified, reconciled commercial revenue only. Stage 1 Read-Only · Autonomous Withdrawals Disabled.</p>
      <table>
        <thead>
          <tr><th>Channel</th><th>Target</th><th>Verified</th><th>Remaining</th><th>%</th></tr>
        </thead>
        <tbody>
          {financial_channels_rows}
        </tbody>
      </table>
    </div>
  </div>

  <!-- Mobile Control Hub -->
  <p class="section-header">Mobile Command Hub</p>
  <div class="metrics-grid" style="margin-bottom: 24px;">
    <div class="metric-card glass-panel" style="display:flex; flex-direction:column; justify-content:center; align-items:center; text-align:center; padding: 24px; cursor: pointer;" onclick="executeMobileAction('backup')">
      <div style="font-size:2rem; margin-bottom: 12px;">💾</div>
      <div class="metric-label" style="margin-bottom:0;">Backup Master Vault</div>
      <div class="metric-unit" style="margin-top: 4px;">Snapshots current state</div>
    </div>
    <div class="metric-card glass-panel" style="display:flex; flex-direction:column; justify-content:center; align-items:center; text-align:center; padding: 24px; cursor: pointer;" onclick="executeMobileAction('rotate')">
      <div style="font-size:2rem; margin-bottom: 12px;">🔐</div>
      <div class="metric-label" style="margin-bottom:0;">Rotate Credentials</div>
      <div class="metric-unit" style="margin-top: 4px;">CSPRNG Vault Rotation</div>
    </div>
    <div class="metric-card glass-panel" style="display:flex; flex-direction:column; justify-content:center; align-items:center; text-align:center; padding: 24px;">
      <div style="font-size:2rem; margin-bottom: 12px;">⚡</div>
      <div class="metric-label">Swarm Directive</div>
      <input type="text" id="directive-input" placeholder="Enter Task..." style="width:100%; background:rgba(0,0,0,0.3); border:1px solid rgba(255,255,255,0.1); color:#fff; padding:8px; border-radius:6px; font-family:'JetBrains Mono', monospace; font-size: 0.75rem; margin-top: 6px;" />
      <button class="btn-premium" style="width:100%; margin-top: 8px; padding: 8px; font-size: 0.75rem;" onclick="executeMobileAction('directive')">Dispatch</button>
    </div>
  </div>

  <script>
    async function executeMobileAction(action) {{
      const apiKey = document.getElementById('api-key-input').value;
      const payload = {{ action: action }};
      if (action === 'directive') {{
        payload.directive = document.getElementById('directive-input').value;
      }}
      try {{
        const res = await fetch('/api/mobile/action', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json', 'x-api-key': apiKey }},
          body: JSON.stringify(payload)
        }});
        const data = await res.json();
        if (data.success) {{
            alert("✅ Action Initiated: " + data.message);
        }} else {{
            alert("❌ Failed: " + (data.detail || data.error));
        }}
      }} catch (err) {{
        alert("❌ Error: " + err);
      }}
    }}
  </script>

  <!-- Sovereign Mesh Nodes -->
  <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
    <p class="section-header" style="margin:0;">Sovereign Mesh Nodes (Tailscale & Hardware Trust)</p>
    <span style="font-size:0.7rem; color:var(--accent); font-family:'JetBrains Mono',monospace;">Live Mesh Polling: 5s</span>
  </div>
  <div class="nodes-grid" id="mesh-nodes-grid">
    {mesh_nodes_html}
  </div>

  <!-- Core Subsystem Daemons -->
  <p class="section-header">Core Subsystem Daemons</p>
  <div class="nodes-grid">
    <div class="node-card">
      <div class="node-icon">🔬</div>
      <div class="node-info">
        <div class="node-name">Ghost Node Agent</div>
        <div class="node-detail">decision_gate.py · PID active</div>
      </div>
      <div class="node-status-dot" style="background:var(--green)"></div>
    </div>
    <div class="node-card">
      <div class="node-icon">📊</div>
      <div class="node-info">
        <div class="node-name">A.M.A.R.A. Dashboard</div>
        <div class="node-detail">port 8000 · uvicorn</div>
      </div>
      <div class="node-status-dot" style="background:var(--green)"></div>
    </div>
    <div class="node-card">
      <div class="node-icon">🧠</div>
      <div class="node-info">
        <div class="node-name">A.T.H.E.N.A. RAG Node</div>
        <div class="node-detail">port 8001 · SQLite Vector Store · {athena_status}</div>
      </div>
      <div class="node-status-dot" style="background:{athena_color}"></div>
    </div>
    <div class="node-card">
      <div class="node-icon">🗄️</div>
      <div class="node-info">
        <div class="node-name">amara-matrix</div>
        <div class="node-detail">PostgreSQL 15 · Truth Log</div>
      </div>
      <div class="node-status-dot" style="background:{'var(--green)' if PG_AVAILABLE else 'var(--yellow)'}"></div>
    </div>
    <div class="node-card">
      <div class="node-icon">⚡</div>
      <div class="node-info">
        <div class="node-name">Ollama Inference</div>
        <div class="node-detail">port 11434 · {ollama_status}</div>
      </div>
      <div class="node-status-dot" style="background:{ollama_color}"></div>
    </div>
    <div class="node-card">
      <div class="node-icon">🛡️</div>
      <div class="node-info">
        <div class="node-name">Sentinel Pipeline</div>
        <div class="node-detail">quarantine_chamber.py · podman</div>
      </div>
      <div class="node-status-dot" style="background:var(--green)"></div>
    </div>
  </div>

  <!-- Active Alerts -->
  <p class="section-header">Active Alerts</p>
  <div class="alerts-box">{alerts_html}</div>

  <!-- Athena Conversational Interface -->
  <div class="query-box">
    <p class="section-header">A.T.H.E.N.A. Neural Conversational Chat</p>
    <div id="chat-window" style="background:rgba(8, 12, 20, 0.8); border:1px solid rgba(255,255,255,0.05); border-radius:8px; padding:16px; height:300px; overflow-y:auto; margin-bottom:12px; font-family:'JetBrains Mono', monospace; font-size:0.8rem; display:flex; flex-direction:column; gap:12px;">
      <div style="color:var(--text-muted)">[SYSTEM] Athena Online. Awaiting queries...</div>
    </div>
    <div class="query-input-row">
      <input id="chat-input" type="text" style="flex: 1; background: rgba(17, 25, 39, 0.8); border: 1px solid rgba(255,255,255,0.1); border-radius: 8px; padding: 12px 16px; color: var(--text); font-family: 'JetBrains Mono', monospace; font-size: 0.85rem; outline: none; transition: border-color 0.2s;" placeholder="Message Athena..." onkeydown="if(event.key==='Enter')sendChatMessage()"/>
      <button class="btn-premium" id="chat-btn" onclick="sendChatMessage()">Send</button>
    </div>
  </div>

  <!-- Live Neural Training Module -->
  <div class="query-box">
    <p class="section-header">Neural Memory Ingestion (Training)</p>
    <div style="font-size:0.8rem;color:var(--text-muted); margin-bottom:8px;">
      Directly inject raw text, intelligence briefs, or architecture data into Athena's vector memory.
    </div>
    <textarea id="train-input" rows="4" placeholder="Paste intelligence here to train Athena..." style="width:100%; background:rgba(17, 25, 39, 0.8); border:1px solid rgba(255,255,255,0.1); border-radius:8px; padding:12px; color:var(--text); font-family:'JetBrains Mono', monospace; font-size:0.8rem; resize:vertical; outline:none; margin-bottom:12px;"></textarea>
    <button class="btn-premium" id="train-btn" style="width:100%; background:linear-gradient(135deg, var(--green), #00cc66);" onclick="submitTraining()">Ingest into Vector Memory</button>
  </div>

  <!-- QuantumFlex Web Terminal -->
  <div class="query-box">
    <p class="section-header">QuantumFlex Web Terminal (CLI)</p>
    <div style="font-size:0.8rem;color:var(--text-muted); margin-bottom:8px;">
      Execute raw `qflex.py` commands on the host machine.
    </div>
    <pre id="cli-output" style="background:rgba(8, 12, 20, 0.8); border:1px solid rgba(255,255,255,0.05); border-radius:8px; padding:12px; min-height:80px; max-height:200px; overflow-y:auto; font-family:'JetBrains Mono', monospace; font-size:0.75rem; color:var(--text); margin-bottom:12px; white-space:pre-wrap;">Console ready.</pre>
    <div class="query-input-row">
      <span style="display:flex; align-items:center; font-family:'JetBrains Mono', monospace; font-size:0.8rem; color:var(--accent);">qflex></span>
      <input id="cli-input" type="text" style="flex: 1; background: rgba(17, 25, 39, 0.8); border: 1px solid rgba(255,255,255,0.1); border-radius: 8px; padding: 12px 16px; color: var(--text); font-family: 'JetBrains Mono', monospace; font-size: 0.85rem; outline: none; transition: border-color 0.2s;" placeholder="status, wealth, pqc, etc." onkeydown="if(event.key==='Enter')executeCLI()"/>
      <button class="btn-premium" id="cli-btn" onclick="executeCLI()">Execute</button>
    </div>
  </div>

  <!-- Two-column tables -->
  <div class="two-col">
    <div>
      <p class="section-header">Telemetry History (PostgreSQL)</p>
      <div class="card">
        <table>
          <thead>
            <tr>
              <th>Timestamp</th><th>iowait</th><th>RAM</th>
              <th>Swap</th><th>Load</th><th>Status</th>
            </tr>
          </thead>
          <tbody>
            {history_rows if history_rows else '<tr><td colspan="6" style="color:var(--text-muted);text-align:center">No data yet — qf-monitor starting</td></tr>'}
          </tbody>
        </table>
      </div>
    </div>
    <div>
      <p class="section-header">Throttle Events (AMARA Reflexes)</p>
      <div class="card">
        <table>
          <thead>
            <tr>
              <th>Time</th><th>Metric</th><th>Value</th>
              <th>Thresh</th><th>Action</th><th>Result</th>
            </tr>
          </thead>
          <tbody>
            {throttle_rows if throttle_rows else '<tr><td colspan="6" style="color:var(--text-muted);text-align:center">No throttle events — environment stable</td></tr>'}
          </tbody>
        </table>
      </div>
    </div>
  </div>

  <!-- Sentinel Ledger History -->
  <p class="section-header">Sentinel Ledger (sentinel_service role)</p>
  <div class="card">
    <table>
      <thead>
        <tr><th>Timestamp</th><th>Drive</th><th>RAM</th><th>CPU</th><th>IOW</th><th>Hash</th><th>Status</th></tr>
      </thead>
      <tbody>
        {''.join(f'<tr><td>{str(s.get("timestamp",""))[:19]}</td><td>{s.get("drive_score",0):.1f}</td><td>{s.get("mem_usage",0):.0f}MB</td><td>{s.get("cpu_usage",0):.2f}%</td><td>{s.get("io_wait",0):.3f}%</td><td style="color:{"var(--green)" if s.get("hash_penalty",0)==0 else "var(--red)"}">{s.get("hash_penalty",0):.0f}</td><td style="color:{"var(--green)" if s.get("status")=="EQUILIBRIUM" else "var(--red)"}">{s.get("status","?")}</td></tr>' for s in sentinel) if sentinel else '<tr><td colspan="7" style="color:var(--text-muted);text-align:center">Awaiting Sentinel data</td></tr>'}
      </tbody>
    </table>
  </div>

  <div class="footer">
    A.M.A.R.A. Agentic Framework v2.0 · Quantum Flex Infrastructure · Zero-Trust · Rootless Podman · Ubuntu 26.04 LTS
  </div>
</div>

<script>
  // Auto-refresh every 30 seconds for the non-live tables
  setTimeout(() => location.reload(), 30000);

  // ── Live Mesh Nodes Polling (Always Updated) ──
  function pillColors(val) {{
    if (val === 'ONLINE' || val === 'VERIFIED' || val === 'ATTESTED' || val === 'AUTHORIZED' || val === 'TRUSTED') {{
      return ['var(--green)', 'rgba(0,255,136,0.12)'];
    }}
    if (val === 'QUARANTINED' || val === 'RESTRICTED') {{
      return ['var(--yellow)', 'rgba(255,204,0,0.14)'];
    }}
    if (val === 'UNVERIFIED') {{
      return ['var(--red, #ff5566)', 'rgba(255,85,102,0.14)'];
    }}
    return ['var(--text-muted)', 'rgba(255,255,255,0.06)'];
  }}

  async function updateMeshNodesLive() {{
    try {{
      const res = await fetch('/api/mesh/nodes');
      if (res.ok) {{
        const data = await res.json();
        const container = document.getElementById('mesh-nodes-grid');
        if (!container) return;
        container.innerHTML = '';
        const icons = {{'qfx-yoga': '💻', 'qfx-pixel': '📱', 'qfx-pavilion': '🛰️', 'g6pro': '🖥️'}};
        const pillCss = "font-size:0.60rem; font-weight:700; padding:2px 6px; border-radius:4px; font-family:'JetBrains Mono',monospace;";
        (data.nodes || []).forEach(n => {{
          const conn = n.connectivity || n.status || 'OFFLINE';
          const ident = n.identity || 'UNVERIFIED';
          const hwInt = n.hardware_integrity || 'UNVERIFIED';
          const authz = n.authorization || 'RESTRICTED';
          const trust = n.trust || 'QUARANTINED';
          const icon = icons[n.id] || '🖥️';
          let dotCol = 'var(--text-muted)';
          if (trust === 'QUARANTINED') {{
            dotCol = 'var(--yellow)';
          }} else if (conn === 'ONLINE' && trust === 'TRUSTED') {{
            dotCol = 'var(--green)';
          }}
          const [cFg, cBg] = pillColors(conn);
          const [iFg, iBg] = pillColors(ident);
          const [hFg, hBg] = pillColors(hwInt);
          const [aFg, aBg] = pillColors(authz);
          const [tFg, tBg] = pillColors(trust);

          const card = document.createElement('div');
          card.className = 'node-card';
          card.innerHTML = `
            <div class="node-icon">${{icon}}</div>
            <div class="node-info" style="flex:1;">
              <div style="display:flex; align-items:center; justify-content:space-between; gap:6px; flex-wrap:wrap; margin-bottom:4px;">
                <div class="node-name" style="margin:0;">${{n.name}}</div>
                <div style="display:flex; gap:4px; flex-wrap:wrap;">
                  <span style="${{pillCss}} color:${{cFg}}; background:${{cBg}};" title="Network Connectivity">CONN:${{conn}}</span>
                  <span style="${{pillCss}} color:${{iFg}}; background:${{iBg}};" title="Tailscale Enrolled Key Match (does not imply hardware attestation)">KEY-ID:${{ident}}</span>
                  <span style="${{pillCss}} color:${{hFg}}; background:${{hBg}};" title="Hardware Integrity Attestation">HW:${{hwInt}}</span>
                  <span style="${{pillCss}} color:${{aFg}}; background:${{aBg}};" title="QuantumFlex Authorization">AUTH:${{authz}}</span>
                  <span style="${{pillCss}} color:${{tFg}}; background:${{tBg}};" title="Zero-Trust Posture">TRUST:${{trust}}</span>
                </div>
              </div>
              <div class="node-detail" style="margin-bottom:2px;"><span style="color:var(--accent);">${{n.ip}}</span> · ${{n.role}}</div>
              <div class="node-detail" style="color:var(--text-muted); font-size:0.65rem;">Attestation: ${{n.hardware_trust}}</div>
            </div>
            <div class="node-status-dot" style="background:${{dotCol}}; box-shadow: 0 0 8px ${{dotCol}};"></div>
          `;
          container.appendChild(card);
        }});
      }}
    }} catch(e) {{
      console.warn("Live mesh poll failed:", e);
    }}
  }}
  setInterval(updateMeshNodesLive, 5000);
  updateMeshNodesLive();

  // ── WebSocket State Reconciliation (The UI Pulse) ──
  const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${{wsProto}}://${{window.location.host}}/ws`);
  
  ws.onmessage = function(event) {{
      const data = JSON.parse(event.data);
      console.log("WebSocket Event:", data);
      
      if (data.type === "TRANSITION") {{
          // Triggered by immune_daemon background thread
          const kemDisplay = document.getElementById("active-kem-display");
          kemDisplay.textContent = data.new_kem;
          
          // Flash animation
          kemDisplay.style.color = "#ff4444";
          setTimeout(() => {{
              kemDisplay.style.color = "var(--accent)";
          }}, 600);
      }}
      
      if (data.type === "THREAT_FLAG") {{
          // Status updated by API
          const tr = document.getElementById("threat-response");
          tr.style.display = "block";
          tr.textContent = `[${{data.timestamp.substring(11,19)}}] OPA Bundle Updated: ${{data.algorithm}} -> ${{data.status}}`;
      }}
  }};

  async function injectThreat(algorithm, status) {{
      const apiKey = document.getElementById('api-key-input').value;
      const resDiv = document.getElementById('threat-response');
      if (!apiKey) {{
          resDiv.style.display = "block";
          resDiv.style.color = "#ff4444";
          resDiv.textContent = "[ERROR] API Key Required for C2 Execution.";
          return;
      }}
      
      try {{
          const res = await fetch('/api/threat_flag', {{
              method: 'POST',
              headers: {{
                  'Content-Type': 'application/json',
                  'x-api-key': apiKey
              }},
              body: JSON.stringify({{algorithm, status}})
          }});
          const data = await res.json();
          resDiv.style.display = "block";
          if (!res.ok) {{
              resDiv.style.color = "#ff4444";
              resDiv.textContent = "[SECURITY VIOLATION] " + data.detail;
          }} else {{
              resDiv.style.color = "var(--green)";
              resDiv.textContent = "[SUCCESS] " + data.message;
          }}
      }} catch (e) {{
          resDiv.style.display = "block";
          resDiv.style.color = "#ff4444";
          resDiv.textContent = "[ERROR] " + e;
      }}
  }}

  async function sendChatMessage() {{
    const input = document.getElementById('chat-input');
    const btn   = document.getElementById('chat-btn');
    const windowDiv = document.getElementById('chat-window');
    const q = input.value.trim();
    if (!q) return;

    input.value = '';
    btn.disabled = true;

    const userMsg = document.createElement('div');
    userMsg.style = 'align-self: flex-end; background:rgba(0, 229, 255, 0.1); border:1px solid rgba(0, 229, 255, 0.2); padding:10px; border-radius:8px; max-width:80%; color:var(--text); width:fit-content; margin-left:auto;';
    userMsg.textContent = "You: " + q;
    windowDiv.appendChild(userMsg);
    windowDiv.scrollTop = windowDiv.scrollHeight;

    const loadingMsg = document.createElement('div');
    loadingMsg.style = 'align-self: flex-start; color:var(--text-muted); font-style:italic;';
    loadingMsg.textContent = "Athena is thinking...";
    windowDiv.appendChild(loadingMsg);
    windowDiv.scrollTop = windowDiv.scrollHeight;

    try {{
      const res = await fetch('/api/query', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{question: q}})
      }});
      const data = await res.json();
      
      windowDiv.removeChild(loadingMsg);
      
      const athenaMsg = document.createElement('div');
      athenaMsg.style = 'align-self: flex-start; background:rgba(124, 58, 237, 0.1); border:1px solid rgba(124, 58, 237, 0.2); padding:10px; border-radius:8px; max-width:80%; color:var(--green); width:fit-content;';
      
      if (data.error) {{
        athenaMsg.style.color = 'var(--red)';
        athenaMsg.textContent = '[ERROR] ' + data.error;
      }} else {{
        athenaMsg.textContent = data.answer + "\\n\\n[SOURCES] " + (data.sources || []).join(', ');
      }}
      windowDiv.appendChild(athenaMsg);
    }} catch(e) {{
      windowDiv.removeChild(loadingMsg);
      const athenaMsg = document.createElement('div');
      athenaMsg.style = 'align-self: flex-start; color:var(--red); padding:10px;';
      athenaMsg.textContent = '[OFFLINE] Athena node unavailable: ' + e;
      windowDiv.appendChild(athenaMsg);
    }}

    windowDiv.scrollTop = windowDiv.scrollHeight;
    btn.disabled = false;
  }}

  async function submitTraining() {{
    const input = document.getElementById('train-input');
    const btn   = document.getElementById('train-btn');
    const text = input.value.trim();
    if (!text) return;

    btn.disabled = true;
    btn.textContent = 'Ingesting...';

    const chunkId = Date.now().toString(16) + Math.floor(Math.random()*1000).toString(16);

    try {{
      const res = await fetch('/v1/athena/ingest', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json', 'x-api-key': document.getElementById('api-key-input').value}},
        body: JSON.stringify({{
          chunk_id: chunkId,
          payload: text,
          metadata: {{ source: "mobile_hud_manual_ingest", timestamp: new Date().toISOString() }}
        }})
      }});
      if (res.ok) {{
        alert("✅ Intelligence successfully queued for Vector Ingestion.");
        input.value = '';
      }} else {{
        alert("❌ Ingestion Failed.");
      }}
    }} catch(e) {{
      alert("❌ Error: " + e);
    }}
    btn.disabled = false;
    btn.textContent = 'Ingest into Vector Memory';
  }}

  async function executeCLI() {{
    const input = document.getElementById('cli-input');
    const btn   = document.getElementById('cli-btn');
    const out   = document.getElementById('cli-output');
    const apiKey = document.getElementById('api-key-input').value;
    const cmd = input.value.trim();
    if (!cmd) return;

    btn.disabled = true;
    out.textContent = "Executing: qflex.py " + cmd + "\\n...";
    
    try {{
      const res = await fetch('/api/mobile/action', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json', 'x-api-key': apiKey }},
        body: JSON.stringify({{action: 'cli', command: cmd}})
      }});
      const data = await res.json();
      if (data.success) {{
        out.textContent = data.output;
      }} else {{
        out.textContent = "[ERROR] " + (data.error || "Unknown Error");
      }}
    }} catch (e) {{
      out.textContent = "[ERROR] " + e;
    }}
    btn.disabled = false;
  }}
</script>
</body>
</html>"""
    return html


if __name__ == "__main__":
    import uvicorn
    dashboard_port = int(os.environ.get("DASHBOARD_PORT", 8000))
    uvicorn.run(app, host=os.environ.get("QF_BIND_HOST", "127.0.0.1"), port=dashboard_port)
