-- 010: persist signed telemetry envelopes beside telemetry_log (append-only)
--
-- Design: docs/design/SIGNED_ENVELOPE_PERSISTENCE.md (G2 envelope kept, G3 content binding).
-- telemetry_log is NOT altered. Each verified signed pulse stores its envelope
-- {key_id, signed, sig} here in the SAME transaction as its telemetry_log row (consumer,
-- behind QF_STORE_ENVELOPES=1), so a stored pulse can always be re-verified and re-submitted.
--
-- Content binding (G3): a second envelope with the same event_id but different bytes is not
-- stored. The trigger records it in telemetry_envelope_conflicts and raises a WARNING (not an
-- error: an error would roll back the conflict record with it). The consumer reads the warning
-- and logs [SECURITY]. An identical re-delivery is a plain ON CONFLICT DO NOTHING.
--
-- Integrity review (2026-11-24): see docs/evidence/envelope-persistence-2026-11-24/README.md.
-- Apply: podman exec -i amara-matrix psql -U rocky -d telemetry -v ON_ERROR_STOP=1 < scripts/sql/010_telemetry_envelopes.sql

BEGIN;

CREATE TABLE IF NOT EXISTS public.telemetry_envelopes (
    event_id         text PRIMARY KEY,
    key_id           text NOT NULL,
    signed           text NOT NULL,
    sig              text NOT NULL CHECK (sig ~ '^[0-9a-f]{128}$'),
    envelope_sha256  text NOT NULL CHECK (envelope_sha256 ~ '^[0-9a-f]{64}$'),
    source           text NOT NULL DEFAULT 'consumer' CHECK (source IN ('consumer', 'kafka_backfill')),
    stored_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.telemetry_envelope_conflicts (
    id               bigserial PRIMARY KEY,
    event_id         text NOT NULL,
    stored_sha256    text NOT NULL,
    offered_sha256   text NOT NULL,
    offered_key_id   text,
    seen_at          timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.telemetry_envelopes OWNER TO amara_admin;
ALTER TABLE public.telemetry_envelope_conflicts OWNER TO amara_admin;

DROP TRIGGER IF EXISTS trg_immutable_telemetry_envelopes ON public.telemetry_envelopes;
CREATE TRIGGER trg_immutable_telemetry_envelopes
    BEFORE DELETE OR UPDATE OR TRUNCATE ON public.telemetry_envelopes
    FOR EACH STATEMENT EXECUTE FUNCTION qf_reject_ledger_mutation();

DROP TRIGGER IF EXISTS trg_immutable_telemetry_envelope_conflicts ON public.telemetry_envelope_conflicts;
CREATE TRIGGER trg_immutable_telemetry_envelope_conflicts
    BEFORE DELETE OR UPDATE OR TRUNCATE ON public.telemetry_envelope_conflicts
    FOR EACH STATEMENT EXECUTE FUNCTION qf_reject_ledger_mutation();

-- SECURITY DEFINER so INSERT-only qf_writer can be checked against existing rows without SELECT.
-- Fixed search_path, no dynamic SQL.
CREATE OR REPLACE FUNCTION public.qf_envelope_content_binding()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    stored text;
BEGIN
    SELECT envelope_sha256 INTO stored FROM public.telemetry_envelopes WHERE event_id = NEW.event_id;
    IF stored IS NOT NULL AND stored <> NEW.envelope_sha256 THEN
        INSERT INTO public.telemetry_envelope_conflicts (event_id, stored_sha256, offered_sha256, offered_key_id)
        VALUES (NEW.event_id, stored, NEW.envelope_sha256, NEW.key_id);
        RAISE WARNING '[QF-ENVELOPE-CONFLICT] event_id % offered different signed content', NEW.event_id;
        RETURN NULL;
    END IF;
    RETURN NEW;
END;
$$;
ALTER FUNCTION public.qf_envelope_content_binding() OWNER TO amara_admin;
REVOKE ALL ON FUNCTION public.qf_envelope_content_binding() FROM PUBLIC;

DROP TRIGGER IF EXISTS trg_envelope_content_binding ON public.telemetry_envelopes;
CREATE TRIGGER trg_envelope_content_binding
    BEFORE INSERT ON public.telemetry_envelopes
    FOR EACH ROW EXECUTE FUNCTION public.qf_envelope_content_binding();

REVOKE ALL ON public.telemetry_envelopes, public.telemetry_envelope_conflicts FROM PUBLIC;
GRANT INSERT ON public.telemetry_envelopes TO qf_writer;
GRANT SELECT ON public.telemetry_envelopes, public.telemetry_envelope_conflicts TO qf_verifier;

COMMIT;
