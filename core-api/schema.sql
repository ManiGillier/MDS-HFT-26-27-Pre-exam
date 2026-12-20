-- KMC database schema
-- Telemetry-only milestone: just the telemetry table.
-- The commands/outbox table comes in milestone 2.

CREATE TABLE IF NOT EXISTS telemetry (
    seq         BIGSERIAL PRIMARY KEY,
    session_id  UUID NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload     JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_telemetry_session
    ON telemetry (session_id, seq DESC);

CREATE INDEX IF NOT EXISTS idx_telemetry_received
    ON telemetry (received_at DESC);

-- Key-value store for persistent state (e.g., current boot_id).
-- Survives core-api restarts so boot detection works across restarts.
CREATE TABLE IF NOT EXISTS meta (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
