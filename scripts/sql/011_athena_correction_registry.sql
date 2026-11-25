-- 011: owner-approved registry of Athena correction notices (append-only)
--
-- A chunk is treated as a correction only if sha256(its exact text) is listed here
-- (src/athena_corrections.py). Caller metadata such as kind=correction is stripped at /ingest.
-- Rows are added by the owner (role rocky), never by a service role.
-- Apply: podman exec -i amara-matrix psql -U rocky -d telemetry -v ON_ERROR_STOP=1 < scripts/sql/011_athena_correction_registry.sql
BEGIN;
CREATE TABLE IF NOT EXISTS public.athena_correction_registry (
    content_sha256  text PRIMARY KEY CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    athena_source   text NOT NULL,
    approved_by     text NOT NULL,
    evidence        text NOT NULL,
    note            text,
    approved_at     timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE public.athena_correction_registry OWNER TO amara_admin;
DROP TRIGGER IF EXISTS trg_immutable_athena_correction_registry ON public.athena_correction_registry;
CREATE TRIGGER trg_immutable_athena_correction_registry
    BEFORE DELETE OR UPDATE OR TRUNCATE ON public.athena_correction_registry
    FOR EACH STATEMENT EXECUTE FUNCTION qf_reject_ledger_mutation();
REVOKE ALL ON public.athena_correction_registry FROM PUBLIC;
GRANT SELECT ON public.athena_correction_registry TO athena_reader, qf_verifier;
COMMIT;
