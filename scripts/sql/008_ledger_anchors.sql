-- 008: ledger anchors (Kafka hardening Phase 2, part 3)
--
-- One row per telemetry pulse the C++ evidence engine accepted: the pulse's event_id and the
-- engine's state root immediately after the append. Joins to telemetry_log on event_id.
-- Append-only (same trigger as telemetry_log). qf_writer may INSERT only; the bridge uses a bare
-- ON CONFLICT DO NOTHING so no SELECT is needed (see 007).
--
-- Apply as the DB superuser:
--   podman exec -i amara-matrix psql -U rocky -d telemetry -v ON_ERROR_STOP=1 < scripts/sql/008_ledger_anchors.sql
-- Rollback (only while empty):
--   DROP TABLE IF EXISTS public.ledger_anchors;

BEGIN;

CREATE TABLE IF NOT EXISTS public.ledger_anchors (
    event_id    text PRIMARY KEY,
    state_root  text NOT NULL CHECK (state_root ~ '^[0-9a-f]{64}$'),
    anchored_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.ledger_anchors OWNER TO amara_admin;
REVOKE ALL ON public.ledger_anchors FROM PUBLIC;
GRANT INSERT ON public.ledger_anchors TO qf_writer;
GRANT SELECT ON public.ledger_anchors TO qf_verifier, athena_reader, amara_dashboard_service;

DROP TRIGGER IF EXISTS trg_immutable_ledger_anchors ON public.ledger_anchors;
CREATE TRIGGER trg_immutable_ledger_anchors
    BEFORE DELETE OR UPDATE OR TRUNCATE ON public.ledger_anchors
    FOR EACH STATEMENT EXECUTE FUNCTION qf_reject_ledger_mutation();

COMMIT;
