# QuantumFlex 14-Day PostgreSQL Integrity & Security Audit Checklist (NEPA Enterprise Deliverable)

**Document ID:** QF-AUDIT-NEPA-2026-11-10  
**Target Prospects:** CenterPoint Commerce & Trade Park (Pittston), Benco Dental, Geodis, MasonHub, Calex Logistics, Luzerne Optical  
**Author:** Chief Architect Rocky / Rahshaun Chambers  
**Security Standard:** QuantumFlex Defense-in-Depth (QF-SB1 / Supa Nov 2026 Hardening Baseline)

---

## 1. Transport Layer Security & Cipher Hardening (TLS 1.3 / CBC Deprecation)

- [ ] **Disable TLS 1.2 CBC Ciphers (Padding-Oracle / Downgrade Defense)**:
  - Verify `ssl_min_protocol_version = 'TLSv1.3'` in `postgresql.conf`.
  - Verify `ssl_ciphers = 'HIGH:!aNULL:!MD5:!CBC:!3DES'` across all PostgreSQL instances and HTTPS reverse proxies (`443` / `9001`).
  - Audit query:
    ```sql
    SHOW ssl_min_protocol_version;
    SHOW ssl_ciphers;
    ```

---

## 2. Default-Deny Role Provisioning & Tri-Role Least Privilege

- [ ] **No-Access Default Onboarding Role (`qf_no_access_default`)**:
  - Every newly provisioned scanner, contractor, or operator identity starts with `NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 0` and `REVOKE ALL ON SCHEMA public`.
- [ ] **Lock Down Administrative & Automation Roles (`amara_admin`)**:
  - Administrative schema-owner accounts must remain `NOLOGIN NOSUPERUSER` during normal runtime.
  - Hard-reject direct chat-to-database MCP write tools (e.g., Grok Bot / Cursor MCP direct DDL/DML).
- [ ] **Tri-Role Operational Separation**:
  - **Append-Only Writer (`qf_monitor_writer` / `qf_writer`)**: `INSERT`-only on explicitly scoped event/telemetry tables; zero `UPDATE`, `DELETE`, or `TRUNCATE`.
  - **Service Verifier (`sentinel_service` / `qf_verifier`)**: `SELECT`-only for automated invariant and health verification.
  - **Cognitive Reader (`athena_reader`)**: `SELECT`-only with `default_transaction_read_only = on`.
- [ ] **Revoke Public Schema Creation**:
  - Execute `REVOKE CREATE ON SCHEMA public FROM PUBLIC;` on every database.

---

## 3. Row-Level Security (RLS) & Token Verification

- [ ] **Force Row-Level Security on Sensitive Multi-Tenant / Billing Tables**:
  - Enable both `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` so even table owners are bound by RLS policies.
  - Verify cryptographic claim/token bindings inside database policies rather than trusting caller-supplied session variables.

---

## 4. Deterministic Versioned SQL Migrations & Immutability

- [ ] **Versioned Offline SQL Migrations (`migrations/YYYYMMDDHHMMSS_<name>.sql`)**:
  - Prohibit ad-hoc or AI-chat direct schema mutations in production.
  - Require numbered, idempotent `.sql` files verified in CI (`quantumflex-ci-governance`) and attested by hardware key (`qf-operator-key`) prior to execution.
- [ ] **Append-Only Ledger Triggers**:
  - Attach `BEFORE UPDATE OR DELETE OR TRUNCATE` triggers raising SQLSTATE `42501` (`insufficient_privilege`) on audit, billing, and telemetry tables.

---

## 5. Outbound-Only Billing & Webhook-Free DMZ Ingestion

- [ ] **Zero Inbound Webhook Ports**:
  - Do not expose internal database hosts or command centers to public inbound webhook traffic.
  - Poll `/v1/events` outbound over TLS 1.3 or read outbound from a quarantined DMZ buffer, scrub through `PrivacyFilter`, and enforce deterministic RFC 4122 UUID v4 idempotency (`sha256` over event ID).
