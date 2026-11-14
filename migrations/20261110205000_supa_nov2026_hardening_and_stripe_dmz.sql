-- ============================================================================
-- QuantumFlex Deterministic Versioned Migration
-- Migration ID : 20261110205000_supa_nov2026_hardening_and_stripe_dmz.sql
-- Author       : Chief Architect Rocky / AMARA Guardian Governance
-- Target DB    : telemetry (127.0.0.1:5432)
-- Auth Gate    : Requires CHIEF_ARCHITECT StrongBox signature (qf-operator-key)
-- ============================================================================
-- Implements:
--   1. TLS 1.2 CBC Cipher Deprecation & TLS 1.3 Enforcement
--   2. Default-Deny Role Provisioning (amara_admin NOLOGIN NOSUPERUSER,
--      quant NOSUPERUSER, qf_no_access_default NOLOGIN)
--   3. Outbound-Only Stripe Billing Ingestion Table (qf_stripe_outbound_events)
--      with deterministic RFC 4122 UUID v4 idempotency and append-only trigger
--   4. Tri-Role Explicit ACL Separation (sentinel_service, athena_reader,
--      qf_monitor_writer)
-- ============================================================================

\set ON_ERROR_STOP on

-- Step 1: System-level TLS hardening (must run outside transaction block)
ALTER SYSTEM SET ssl_min_protocol_version = 'TLSv1.3';
ALTER SYSTEM SET ssl_ciphers = 'HIGH:!aNULL:!MD5:!CBC:!3DES';
SELECT pg_reload_conf();

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

-- Step 2: Preflight & Superuser Authority Verification
DO $preflight$
BEGIN
    IF current_database() <> 'telemetry' THEN
        RAISE EXCEPTION '[QF-MIGRATION-GATE] Wrong database: expected telemetry, got %', current_database();
    END IF;
    IF current_setting('is_superuser') <> 'on' THEN
        RAISE EXCEPTION '[QF-MIGRATION-GATE] Superuser authority (rocky) required for DDL migration';
    END IF;
END
$preflight$;

-- Step 3: Default-Deny Role Hardening & No-Access Onboarding Template
DO $roles$
BEGIN
    -- Ensure amara_admin is strictly locked (zero MCP/chat write bypass)
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'amara_admin') THEN
        ALTER ROLE amara_admin WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;

    -- Ensure quant is non-superuser (rocky is sole manual superuser)
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'quant') THEN
        ALTER ROLE quant WITH NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION;
    END IF;

    -- Create default-deny onboarding role template (Supabase Nov 2026 No-Access pattern)
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'qf_no_access_default') THEN
        CREATE ROLE qf_no_access_default WITH
            NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 0;
    END IF;

    -- Ensure tri-role principals exist with least privilege
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sentinel_service') THEN
        CREATE ROLE sentinel_service WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'athena_reader') THEN
        CREATE ROLE athena_reader WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'qf_monitor_writer') THEN
        CREATE ROLE qf_monitor_writer WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2;
    END IF;
END
$roles$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL PRIVILEGES ON SCHEMA public FROM qf_no_access_default;

-- Step 4: Outbound-Only Stripe Event Ledger Table (Zero Inbound Webhook Ports)
CREATE TABLE IF NOT EXISTS public.qf_stripe_outbound_events (
    id BIGSERIAL PRIMARY KEY,
    stripe_event_id VARCHAR(128) NOT NULL UNIQUE,
    idempotency_uuid UUID NOT NULL UNIQUE,
    event_type VARCHAR(64) NOT NULL,
    livemode BOOLEAN NOT NULL DEFAULT FALSE,
    amount_cents BIGINT NOT NULL CHECK (amount_cents >= 0),
    currency VARCHAR(12) NOT NULL,
    customer_hash CHAR(64) NOT NULL,
    payload_sha256 CHAR(64) NOT NULL,
    privacy_filter_passed BOOLEAN NOT NULL DEFAULT TRUE CHECK (privacy_filter_passed = TRUE),
    source_channel VARCHAR(32) NOT NULL DEFAULT 'STRIPE_OUTBOUND_TLS13',
    polled_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CHECK (event_type IN ('payment_intent.succeeded', 'invoice.paid'))
);

CREATE INDEX IF NOT EXISTS idx_stripe_outbound_event_type
    ON public.qf_stripe_outbound_events(event_type);

-- Enable Row Level Security (RLS) with Force RLS
ALTER TABLE public.qf_stripe_outbound_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.qf_stripe_outbound_events FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS policy_stripe_outbound_insert_writer ON public.qf_stripe_outbound_events;
CREATE POLICY policy_stripe_outbound_insert_writer ON public.qf_stripe_outbound_events
    FOR INSERT
    TO qf_monitor_writer
    WITH CHECK (privacy_filter_passed = TRUE AND livemode = FALSE);

DROP POLICY IF EXISTS policy_stripe_outbound_select_readers ON public.qf_stripe_outbound_events;
CREATE POLICY policy_stripe_outbound_select_readers ON public.qf_stripe_outbound_events
    FOR SELECT
    TO sentinel_service, athena_reader
    USING (TRUE);

-- Step 5: Enforce Append-Only Immutability Trigger on qf_stripe_outbound_events
CREATE OR REPLACE FUNCTION public.qf_reject_stripe_event_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION '[QF-IMMUTABLE-LEDGER] Forbidden % operation on append-only table %.%',
        TG_OP, TG_TABLE_SCHEMA, TG_TABLE_NAME
        USING ERRCODE = '42501';
END;
$$;

DROP TRIGGER IF EXISTS trg_immutable_qf_stripe_outbound_events ON public.qf_stripe_outbound_events;
CREATE TRIGGER trg_immutable_qf_stripe_outbound_events
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.qf_stripe_outbound_events
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.qf_reject_stripe_event_mutation();

-- Step 6: Explicit Tri-Role Grants (sentinel_service, athena_reader, qf_monitor_writer)
REVOKE ALL ON TABLE public.qf_stripe_outbound_events FROM PUBLIC, qf_no_access_default;

GRANT USAGE ON SCHEMA public TO sentinel_service, athena_reader, qf_monitor_writer;

-- qf_monitor_writer: INSERT-only on outbound Stripe events
GRANT INSERT (
    stripe_event_id,
    idempotency_uuid,
    event_type,
    livemode,
    amount_cents,
    currency,
    customer_hash,
    payload_sha256,
    privacy_filter_passed,
    source_channel
) ON public.qf_stripe_outbound_events TO qf_monitor_writer;

GRANT USAGE, SELECT ON SEQUENCE public.qf_stripe_outbound_events_id_seq TO qf_monitor_writer;

-- sentinel_service & athena_reader: SELECT-only for verification and RAG auditing
GRANT SELECT ON public.qf_stripe_outbound_events TO sentinel_service, athena_reader;
ALTER ROLE athena_reader SET default_transaction_read_only = on;

COMMIT;
SELECT 'MIGRATION_20261110205000_APPLIED_OK' AS status;
