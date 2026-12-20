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

-- Command outbox (Pattern A — durable outbox + idempotent delivery).
-- Status machine: PENDING -> SENT -> ACKED
--                 SENT -> PENDING (ACK timeout / NAK / bridge loss, with backoff)
--                 SENT -> FAILED (max attempts exhausted)
--                 PENDING -> SUPERSEDED (stale state command: a newer
--                   same-verb row is already ACKed — latest-wins
--                   coalescing, field bug fix 2026-12-20)
CREATE TABLE IF NOT EXISTS commands (
    id             UUID PRIMARY KEY,
    short_id       TEXT NOT NULL UNIQUE,        -- 8-hex cmdId typed into the terminal
    verb           TEXT NOT NULL,               -- GUIDE | THROTTLE | STAGE | ABORT
    payload        JSONB NOT NULL,              -- e.g. {"target": "HEADING", "heading": 90, "pitch": 80}
    cmd_class      TEXT NOT NULL,               -- 'state' | 'event'
    status         TEXT NOT NULL DEFAULT 'PENDING'
                   CHECK (status IN ('PENDING','SENT','ACKED','FAILED','SUPERSEDED')),
    attempts       INT  NOT NULL DEFAULT 0,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    acked_at       TIMESTAMPTZ,
    last_error     TEXT
);

CREATE INDEX IF NOT EXISTS idx_commands_status
    ON commands (status, created_at);

CREATE INDEX IF NOT EXISTS idx_commands_due
    ON commands (status, next_attempt_at);
