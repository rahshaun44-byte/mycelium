# QuantumFlex Foundation v1.0 — Unified Deployment Runbook

**System:** QuantumFlex Sovereign Infrastructure Stack  
**Host Architecture:** `qfx-yoga` (Lenovo Yoga 7 2-in-1, Linux AMD64)  
**Operating Stage:** `STAGE_1_READ_ONLY`  
**Max Automated Settlement Payout:** `$0.00 (LOCKED)`  
**Live Payment Observation:** `ENABLED`  

---

## 1. Architecture Overview

QuantumFlex Foundation v1.0 integrates payment observation, stablecoin settlement preparation, multi-chain blockchain connectivity, smart contract compilation and invariant testing, independent cryptographic verification, and cognitive memory orchestration into a unified local sovereign daemon stack.

```
+-----------------------------------------------------------------------------------+
|                        QUANTUMFLEX FOUNDATION v1.0                                |
|                                                                                   |
|  [ Inbound Payment ]               [ Blockchain Settlement & Observation ]       |
|  Stripe Webhook (:8443)            Circle Arc Testnet (:5042002)                  |
|          |                         Base Sepolia Testnet (:84532)                  |
|          v                         Solana Devnet (SPL-USDC 6 Decimals)            |
|  Cloudflare Quick Tunnel           Multi-RPC Diversity & Anti-Collusion Engine    |
|          |                                              |                         |
|          +----------------------+-----------------------+                         |
|                                 |                                                 |
|                                 v                                                 |
|                     CORE API GATEWAY (:8080)                                      |
|                    Operating Stage: STAGE_1_READ_ONLY                             |
|                    Settlement Cap: $0.00 (LOCKED)                                 |
|                                 |                                                 |
|         +-----------------------+-----------------------+                         |
|         |                                               |                         |
|         v                                               v                         |
|  COGNITIVE LAYER                                ASSURANCE & VERIFICATION          |
|  - A.T.H.E.N.A. RAG (:8001)                     - Foundry (Solc 0.8.24, 68 Tests) |
|  - Local Ollama Engine                          - IVE Merkle Engine (RFC 6962)    |
|  - A.M.A.R.A. Dashboard (:8000)                 - CircleCI Governance Pipeline    |
+-----------------------------------------------------------------------------------+
```

---

## 2. Infrastructure Services Inventory & Ports

| Service Name | systemd Unit | Local Port | Role & Boundary |
| :--- | :--- | :--- | :--- |
| **Core API Gateway** | `api-node.service` | `127.0.0.1:8080` | Central routing, status, and gated settlement dry-runs. |
| **A.M.A.R.A. HUD** | `amara-dashboard.service` | `127.0.0.1:8000` | Real-time telemetry, mesh status, infrastructure status. |
| **A.T.H.E.N.A. Cognitive** | `athena-node.service` | `127.0.0.1:8001` | Cognitive memory, RAG vector retrieval. |
| **Stripe Ingress Daemon** | `quantumflex-stripe-ingress.service` | `127.0.0.1:8443` | Isolated HMAC-SHA256 live webhook ingestion. |
| **Cloudflare Quick Tunnel** | Background `cloudflared` | Dynamic HTTPS | Zero-port-forwarding public ingress to port 8443. |
| **Ollama Local Engine** | `ollama.service` | `127.0.0.1:11434` | Local model inference (7 models). |

---

## 3. Service Lifecycle & Commands

### Status & Verification
```bash
# Check full infrastructure control center report
python3 scripts/operational_dashboard.py --infra

# Check live API endpoints
curl -s http://127.0.0.1:8000/api/v1/infrastructure/status | jq .
curl -s http://127.0.0.1:8080/status | jq .

# Run Independent Verification Engine (IVE) manifest check
python3 scripts/assurance/qf_independent_verification_engine.py --verify-all-production

# Run Foundry smart contract verification (68 tests)
forge test -v
```

### Starting and Restarting Core Services
```bash
# Restart Core API
systemctl --user restart api-node

# Restart Operational Dashboard
systemctl --user restart amara-dashboard

# Restart Isolated Stripe Ingress
systemctl --user restart quantumflex-stripe-ingress

# Check status of all running QuantumFlex user units
systemctl --user list-units "quantumflex*" "api-node*" "amara*" "athena*"
```

---

## 4. Blockchain & Network Connectivity Matrix

| Network | Chain ID / Type | Protocol | Configured RPC URL | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Circle Arc Testnet** | `5042002` | EVM (L1) | `https://rpc.testnet.arc.io` | `TESTNET_CONNECTED` |
| **Base Sepolia** | `84532` | EVM (L2) | `https://sepolia.base.org` | `TESTNET_CONNECTED` |
| **Solana Devnet** | Genesis: `EtWTRABZa...` | Non-EVM | `https://api.devnet.solana.com` | `DEVNET_CONNECTED` |
| **Multi-RPC Quorum** | Quorum >= 2 ASNs | Anti-Collusion | Distinct autonomous operators (AWS, GCP, BareMetal) | `OPERATIONAL` |

---

## 5. Security & Settlement Boundaries

1. **Operating Stage Lock**:
   - `OperatingStage.STAGE_1_READ_ONLY` is strictly enforced.
   - Payout ceiling is `$0.00`.
   - Outbound blockchain settlement authorization is permanently rejected.
2. **Payment Observation Mode**:
   - Live Stripe payments ($1.00 reference captured in Experiment 001) are observed, signature-verified, and recorded in SQLite WAL stores with zero live fund egress.
3. **Attack Surface Minimization**:
   - The public Cloudflare Tunnel points exclusively to the isolated ingress server on port `8443`.
   - Ports `8080`, `8000`, `8001`, and `5432` bind strictly to loopback (`127.0.0.1`) and are inaccessible from the public internet.
4. **Clean-Room Verification**:
   - The signed production manifest (`artifacts/qf_production_01_manifest.json`) is preserved bit-exact (`f8a6f8ad...`).
