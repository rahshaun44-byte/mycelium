# QuantumFlex Operational Security Research Policy & Rules of Engagement (RoE)

**Document ID:** QF-SEC-POLICY-001  
**Classification:** Operational Governance Doctrine  
**Effective Date:** November 21, 2026  
**Governing Unit:** QuantumFlex Autonomous Research & Security Engineering Unit  

---

## 1. Purpose & Strategic Mission

QuantumFlex operates an autonomous, evidence-driven smart contract verification and cryptographic security research apparatus. The objective of this policy is to establish an uncompromised, legally sound, and cryptographically verified foundation for white-hat security research, vulnerability discovery, and bug bounty participation.

Finding a potential vulnerability or protocol design flaw is strictly distinct from authorization to exploit it. QuantumFlex conducts security operations exclusively under good-faith security research principles, respecting formal program scopes, legal statutes, and professional disclosure ethics.

---

## 2. Legal Framework & Regulatory Anchors

### 2.1 US Computer Fraud and Abuse Act (CFAA) Compliance
- **Statute:** 18 U.S.C. § 1030.
- **DOJ Guidance:** United States Department of Justice prosecutorial policy explicitly recognizes good-faith security research conducted to identify and patch security vulnerabilities without causing harm, accessing restricted systems without authorization, or extracting financial value.
- **QuantumFlex Boundary:** QuantumFlex operates strictly within the perimeter of public open-source analysis, local simulation, and authorized bug bounty scope.

### 2.2 Immunefi & Program Safe Harbor Provisions
- Research conducted on bug bounty targets (such as Aave, Hyperlane, USDT0) must strictly comply with the target program's specific Immunefi terms.
- **Safe Harbor Requirement:** Activities must remain confined to authorized asset lists, respect testing exclusions, and follow Coordinated Vulnerability Disclosure (CVD).

---

## 3. Operational Matrix: Permitted vs. Strictly Prohibited

| Activity | Operational Status | Enforcement Mechanism |
|---|---|---|
| **Public Source Code Audit & Differential Review** | **PERMITTED** | Read-only extraction via verified block explorers (Sourcify, Etherscan) & public Git mirrors |
| **Local Static Analysis & AST Inspection (Slither, Aderyn)** | **PERMITTED** | Local containerized execution |
| **Local Foundry / Hardhat Test Authoring** | **PERMITTED** | Local isolated execution under systemd resource constraints |
| **Halmos Symbolic Execution & Formal Verification (F\*, Z3)** | **PERMITTED** | Local automated provers |
| **Local Fork PoC Reproduction (Anvil / Hardhat Fork)** | **PERMITTED** | Read-only RPC state cache; ephemeral local memory fork |
| **Private Coordinated Disclosure via Immunefi / Security Portals** | **PERMITTED** | Cryptographically signed, encrypted vulnerability dossiers |
| **Live Mainnet / Public Testnet Exploitation** | **STRICTLY PROHIBITED** | Fail-closed network isolation; zero broadcast capability |
| **Unauthorized Fund Extraction or Value Movement** | **STRICTLY PROHIBITED** | Hardcoded policy gate; mainnet transfer cap \$0.00 |
| **Denial-of-Service (DoS) on RPCs or Sequencers** | **STRICTLY PROHIBITED** | Local rate limits & read-only caching |
| **Testing Assets Outside Express Program Scope** | **STRICTLY PROHIBITED** | Scope verification checklist mandatory prior to audit launch |
| **Public Weaponized Disclosure or Coercive Demands** | **STRICTLY PROHIBITED** | Disclose exclusively via authorized security channels |

---

## 4. The QuantumFlex Evidence Pipeline Standards

Every security audit conducted under the QuantumFlex framework must produce verifiable, reproducible, and legally defensible artifacts:

1. **Source Provenance Verification:**
   All audited bytecode must be matched 100% against on-chain deployed bytecode using exact compiler settings (metadata hash, optimization runs, EVM version).
2. **Local-Only Reproduction:**
   Proof-of-concept tests must run entirely within local test runners (Foundry `forge test` or Halmos `halmos`) without relying on state-changing transactions against remote networks.
3. **Structured Evidence Dossier:**
   Findings must be formalized into machine-readable JSON dossiers (`*_AUDIT_DOSSIER.json`) and publication-grade reports (`*_AUDIT_REPORT.md`).
4. **Distinction of Evidence:**
   The verification record must explicitly distinguish between proven formal invariants against a static snapshot and claims of coverage over unmanifested or future commits.

---

## 5. Next Steps for Engagement: Scope-First Protocol

Before launching an audit into any protocol (including **Aave**, **Hyperlane**, or **USDT0**):
1. **Scope Verification:** Verify the active bounty scope, in-scope smart contract addresses, reward tiers, and explicit exclusions on Immunefi.
2. **Local Environment Isolation:** Clone target code into isolated workspaces with dedicated git tracking ignores.
3. **Evidence Generation:** Run deterministic unit tests, symbolic paths, and invariants.
4. **Responsible Reporting:** If an eligible high or critical impact issue is verified, submit through official channels with full reproducible local test scaffolding.
