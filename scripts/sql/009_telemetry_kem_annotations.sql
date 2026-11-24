-- 009: append-only KEM annotations for telemetry_log rows recorded as "KEM: NULL"
--
-- Why: until 2026-11-24 ~18:36 the Kafka consumer read 'active_kem', a key the forwarder no
-- longer sent, so every note said "PQC KEM: NULL". telemetry_log is append-only (trigger
-- trg_immutable_telemetry_log) and is NOT edited. Instead each affected row gets one
-- annotation saying what the original pulse actually carried, and on what evidence.
--
-- basis values:
--   kafka_signed_envelope      matched by event_id to a pulse in qf-telemetry whose Ed25519
--                              signature verified against the pinned key (offset recorded)
--   kafka_unsigned_pulse       matched by event_id to a pre-signing pulse: value as sent,
--                              not cryptographically verified
--   not_recoverable_no_kafka   row has an event_id but that pulse is not in the topic
--   not_recoverable_no_event_id row predates event_id; no reliable link to a pulse
--
-- Integrity review (docs/design/SIGNED_ENVELOPE_PERSISTENCE.md section 6, applied 2026-11-24):
-- not in the QF-PRODUCTION-01 seal or provenance manifest; reuses qf_reject_ledger_mutation();
-- full pg_dump taken first (~/qf-private/db-backups/telemetry-pre-009-*.dump); applied to a
-- scratch restore before production.
--
-- Apply:  podman exec -i amara-matrix psql -U rocky -d telemetry -v ON_ERROR_STOP=1 < scripts/sql/009_telemetry_kem_annotations.sql

BEGIN;

CREATE TABLE IF NOT EXISTS public.telemetry_kem_annotations (
    telemetry_log_id      integer PRIMARY KEY,
    event_id              text,
    kem_label             text,
    runtime_kem_verified  boolean,
    basis                 text NOT NULL CHECK (basis IN (
                              'kafka_signed_envelope', 'kafka_unsigned_pulse',
                              'not_recoverable_no_kafka', 'not_recoverable_no_event_id')),
    kafka_offset          bigint,
    annotation_run        text NOT NULL,
    annotated_at          timestamptz NOT NULL DEFAULT now(),
    CHECK ((basis LIKE 'kafka_%') = (kem_label IS NOT NULL AND kafka_offset IS NOT NULL))
);

ALTER TABLE public.telemetry_kem_annotations OWNER TO amara_admin;

DROP TRIGGER IF EXISTS trg_immutable_telemetry_kem_annotations ON public.telemetry_kem_annotations;
CREATE TRIGGER trg_immutable_telemetry_kem_annotations
    BEFORE DELETE OR UPDATE OR TRUNCATE ON public.telemetry_kem_annotations
    FOR EACH STATEMENT EXECUTE FUNCTION qf_reject_ledger_mutation();

REVOKE ALL ON public.telemetry_kem_annotations FROM PUBLIC;
GRANT SELECT ON public.telemetry_kem_annotations TO qf_verifier, athena_reader, amara_dashboard_service;

-- Readers see every reading with the best-known KEM; the original note is kept beside it.
CREATE OR REPLACE VIEW public.telemetry_log_kem_annotated AS
SELECT t.id, t.event_id, t.timestamp, t.node_id, t.status, t.note AS note_as_recorded,
       COALESCE(a.kem_label,
                CASE WHEN t.note LIKE '%KEM: NULL%' THEN NULL
                     ELSE substring(t.note from 'PQC KEM: ([^|]+?) \|') END) AS kem,
       a.basis AS kem_basis, a.kafka_offset AS kem_evidence_offset
FROM public.telemetry_log t
LEFT JOIN public.telemetry_kem_annotations a ON a.telemetry_log_id = t.id;

ALTER VIEW public.telemetry_log_kem_annotated OWNER TO amara_admin;
REVOKE ALL ON public.telemetry_log_kem_annotated FROM PUBLIC;
GRANT SELECT ON public.telemetry_log_kem_annotated TO qf_verifier, athena_reader, amara_dashboard_service;

COMMIT;
