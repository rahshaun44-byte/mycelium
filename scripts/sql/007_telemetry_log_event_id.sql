-- 007: replay-safe telemetry ingestion (Kafka hardening Phase 0, item 7)
--
-- The forwarder stamps every pulse with a uuid4 event_id; the consumer used to
-- drop it. With event_id stored under a unique index, the consumer can use
-- INSERT ... ON CONFLICT DO NOTHING, so a replayed offset becomes a no-op
-- instead of a duplicate row. qf_writer keeps INSERT-only — but only with the
-- bare form: ON CONFLICT (event_id) requires SELECT on event_id and fails
-- with "permission denied" (verified 2026-11-23 as qf_writer).
--
-- Pre-existing rows keep event_id NULL. NULLs are distinct under a unique
-- index, so no backfill (and no UPDATE against the immutability trigger).
--
-- Apply as the DB superuser:
--   podman exec -i amara-matrix psql -U rocky -d telemetry -v ON_ERROR_STOP=1 < scripts/sql/007_telemetry_log_event_id.sql
-- Rollback:
--   DROP INDEX IF EXISTS telemetry_log_event_id_key; ALTER TABLE telemetry_log DROP COLUMN IF EXISTS event_id;

BEGIN;

ALTER TABLE public.telemetry_log ADD COLUMN IF NOT EXISTS event_id text;

CREATE UNIQUE INDEX IF NOT EXISTS telemetry_log_event_id_key
    ON public.telemetry_log (event_id);

COMMIT;
