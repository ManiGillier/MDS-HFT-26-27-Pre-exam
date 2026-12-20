"""Database access for core-api using psycopg (PostgreSQL)."""

import os
import json
import logging
from contextlib import asynccontextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

log = logging.getLogger("core-api.db")

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://postgres:kmc@db:5432/kmc"
)

pool: ConnectionPool | None = None


def init_pool() -> ConnectionPool:
    global pool
    pool = ConnectionPool(
        DATABASE_URL,
        min_size=1,
        max_size=5,
        kwargs={"row_factory": dict_row, "autocommit": True},
    )
    return pool


def close_pool() -> None:
    global pool
    if pool:
        pool.close()
        pool = None


def get_pool() -> ConnectionPool:
    if pool is None:
        return init_pool()
    return pool


def insert_telemetry(session_id: str, payload: dict[str, Any]) -> int:
    """Insert a telemetry sample, return its seq number."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO telemetry (session_id, payload) "
                "VALUES (%s, %s) RETURNING seq",
                (session_id, json.dumps(payload)),
            )
            row = cur.fetchone()
            return row["seq"]


def get_latest_telemetry(session_id: str | None = None) -> dict | None:
    """Get the most recent telemetry sample."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            if session_id:
                cur.execute(
                    "SELECT seq, session_id, received_at, payload "
                    "FROM telemetry WHERE session_id = %s "
                    "ORDER BY seq DESC LIMIT 1",
                    (session_id,),
                )
            else:
                cur.execute(
                    "SELECT seq, session_id, received_at, payload "
                    "FROM telemetry ORDER BY seq DESC LIMIT 1"
                )
            row = cur.fetchone()
            if row:
                row["payload"] = json.loads(row["payload"]) if isinstance(
                    row["payload"], str
                ) else row["payload"]
                return row
            return None


def get_telemetry_history(
    limit: int = 300, session_id: str | None = None
) -> list[dict]:
    """Get recent telemetry samples, oldest first."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            if session_id:
                cur.execute(
                    "SELECT seq, session_id, received_at, payload "
                    "FROM telemetry WHERE session_id = %s "
                    "ORDER BY seq DESC LIMIT %s",
                    (session_id, limit),
                )
            else:
                cur.execute(
                    "SELECT seq, session_id, received_at, payload "
                    "FROM telemetry ORDER BY seq DESC LIMIT %s",
                    (limit,),
                )
            rows = cur.fetchall()
            for row in rows:
                if isinstance(row["payload"], str):
                    row["payload"] = json.loads(row["payload"])
            rows.reverse()  # oldest first
            return rows


def get_stats() -> dict:
    """Get database statistics."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM telemetry")
            total = cur.fetchone()["n"]
            cur.execute(
                "SELECT COUNT(DISTINCT session_id) AS n FROM telemetry"
            )
            sessions = cur.fetchone()["n"]
            return {"total_samples": total, "sessions": sessions}


def get_meta(key: str) -> str | None:
    """Get a value from the meta key-value store."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM meta WHERE key = %s", (key,))
            row = cur.fetchone()
            return row["value"] if row else None


def set_meta(key: str, value: str) -> None:
    """Set a value in the meta key-value store (upsert)."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO meta (key, value, updated_at) "
                "VALUES (%s, %s, now()) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, "
                "updated_at = now()",
                (key, value),
            )


def clear_telemetry() -> int:
    """Delete all telemetry rows. Returns the number of rows deleted."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM telemetry")
            return cur.rowcount


# ---- Command outbox store (Pattern A) ----
# These functions form the store interface used by dispatcher.Dispatcher.
# Tests substitute an in-memory fake with the same function names.

_CMD_COLS = ("id, short_id, verb, payload, cmd_class, status, attempts, "
             "created_at, updated_at, next_attempt_at, acked_at, last_error")


def _row_to_dict(row: dict) -> dict:
    """Convert a commands row to a JSON-safe dict."""
    out = dict(row)
    for k in ("created_at", "updated_at", "next_attempt_at", "acked_at"):
        if out.get(k) is not None:
            out[k] = out[k].isoformat()
    if isinstance(out.get("payload"), str):
        out["payload"] = json.loads(out["payload"])
    out["id"] = str(out["id"])
    return out


def cmd_insert(short_id: str, verb: str, payload: dict, cmd_class: str) -> dict:
    """Insert a new PENDING command. Returns the created row."""
    import uuid
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO commands (id, short_id, verb, payload, cmd_class) "
                f"VALUES (%s, %s, %s, %s, %s) RETURNING {_CMD_COLS}",
                (str(uuid.uuid4()), short_id, verb, json.dumps(payload), cmd_class),
            )
            return _row_to_dict(cur.fetchone())


def cmd_list(limit: int = 50) -> list[dict]:
    """List commands, newest first."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_CMD_COLS} FROM commands ORDER BY created_at DESC LIMIT %s",
                (limit,),
            )
            return [_row_to_dict(r) for r in cur.fetchall()]


def cmd_due_pending(limit: int = 1) -> list[dict]:
    """PENDING rows whose backoff has elapsed, oldest first."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_CMD_COLS} FROM commands "
                f"WHERE status = 'PENDING' AND next_attempt_at <= now() "
                f"ORDER BY created_at ASC LIMIT %s",
                (limit,),
            )
            return [_row_to_dict(r) for r in cur.fetchall()]


def cmd_sent_rows() -> list[dict]:
    """All rows currently in SENT status, oldest first."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_CMD_COLS} FROM commands "
                f"WHERE status = 'SENT' ORDER BY created_at ASC"
            )
            return [_row_to_dict(r) for r in cur.fetchall()]


def cmd_mark_sent(row_id: str) -> dict:
    """Transition PENDING -> SENT (attempts+1). Returns the updated row."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE commands SET status = 'SENT', attempts = attempts + 1, "
                f"updated_at = now() WHERE id = %s RETURNING {_CMD_COLS}",
                (row_id,),
            )
            return _row_to_dict(cur.fetchone())


def cmd_newer_acked_same_verb(row: dict) -> str | None:
    """short_id of a NEWER ACKed row with the same verb, or None.

    Latest-wins coalescing for state commands: a stale (re)delivery must
    never overwrite a newer command that already took effect. Field bug
    2026-12-20: a redelivered THROTTLE 1.0 (ACK lost) was re-typed after
    a newer THROTTLE 0 had been ACKed, forcing the throttle back to 100%
    mid-ascent. Comparison by created_at (id is a UUID, not ordered).
    """
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT short_id FROM commands WHERE verb = %s "
                "AND status = 'ACKED' AND created_at > %s "
                "ORDER BY created_at DESC LIMIT 1",
                (row["verb"], row["created_at"]),
            )
            r = cur.fetchone()
            return r["short_id"] if r else None


def cmd_supersede(row_id: str, by_short_id: str) -> dict | None:
    """Mark a PENDING state row SUPERSEDED (never sent). Returns the row."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE commands SET status = 'SUPERSEDED', last_error = %s, "
                f"updated_at = now() WHERE id = %s AND status = 'PENDING' "
                f"RETURNING {_CMD_COLS}",
                (f"superseded by newer {by_short_id}", row_id),
            )
            r = cur.fetchone()
            return _row_to_dict(r) if r else None


def cmd_check_timeouts(ack_timeout_s: float, max_attempts: int,
                       backoff_cap_s: float) -> list[tuple[dict, str]]:
    """Find SENT rows past the ACK timeout and transition them.

    Returns a list of (row, event) where event is 'retry' (back to PENDING
    with backoff) or 'failed' (max attempts exhausted).
    """
    transitions = []
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_CMD_COLS} FROM commands "
                f"WHERE status = 'SENT' "
                f"AND updated_at < now() - (%s || ' seconds')::interval",
                (str(ack_timeout_s),),
            )
            stale = cur.fetchall()
            for row in stale:
                attempts = row["attempts"]
                if attempts >= max_attempts:
                    cur.execute(
                        f"UPDATE commands SET status = 'FAILED', updated_at = now(), "
                        f"last_error = 'max attempts exhausted' "
                        f"WHERE id = %s RETURNING {_CMD_COLS}",
                        (row["id"],),
                    )
                    transitions.append((_row_to_dict(cur.fetchone()), "failed"))
                else:
                    backoff = min(2.0 ** (attempts - 1), backoff_cap_s)
                    cur.execute(
                        f"UPDATE commands SET status = 'PENDING', updated_at = now(), "
                        f"next_attempt_at = now() + (%s || ' seconds')::interval, "
                        f"last_error = 'ack timeout' "
                        f"WHERE id = %s RETURNING {_CMD_COLS}",
                        (str(backoff), row["id"]),
                    )
                    transitions.append((_row_to_dict(cur.fetchone()), "retry"))
    return transitions


def cmd_recover_sent() -> list[dict]:
    """SENT -> PENDING (core-api/bridge restart recovery). Returns rows."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE commands SET status = 'PENDING', updated_at = now(), "
                f"next_attempt_at = now(), last_error = 'recovered after restart' "
                f"WHERE status = 'SENT' RETURNING {_CMD_COLS}"
            )
            return [_row_to_dict(r) for r in cur.fetchall()]


def cmd_get_by_short_id(short_id: str) -> dict | None:
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_CMD_COLS} FROM commands WHERE short_id = %s",
                (short_id,),
            )
            row = cur.fetchone()
            return _row_to_dict(row) if row else None


def cmd_mark_acked(short_id: str) -> dict | None:
    """SENT -> ACKED. Returns the row, or None if not in SENT."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE commands SET status = 'ACKED', acked_at = now(), "
                f"updated_at = now(), last_error = NULL "
                f"WHERE short_id = %s AND status = 'SENT' RETURNING {_CMD_COLS}",
                (short_id,),
            )
            row = cur.fetchone()
            return _row_to_dict(row) if row else None


def cmd_mark_nak(short_id: str, reason: str, max_attempts: int,
                 backoff_cap_s: float) -> tuple[dict, str] | None:
    """Handle a NAK: SENT -> PENDING (backoff) or FAILED (max attempts).

    Returns (row, event) with event 'retry' or 'failed', or None if the
    row is not in SENT.
    """
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_CMD_COLS} FROM commands "
                f"WHERE short_id = %s AND status = 'SENT'",
                (short_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            if row["attempts"] >= max_attempts:
                cur.execute(
                    f"UPDATE commands SET status = 'FAILED', updated_at = now(), "
                    f"last_error = %s WHERE id = %s RETURNING {_CMD_COLS}",
                    (f"nak: {reason}", row["id"]),
                )
                return (_row_to_dict(cur.fetchone()), "failed")
            backoff = min(2.0 ** (row["attempts"] - 1), backoff_cap_s)
            cur.execute(
                f"UPDATE commands SET status = 'PENDING', updated_at = now(), "
                f"next_attempt_at = now() + (%s || ' seconds')::interval, "
                f"last_error = %s WHERE id = %s RETURNING {_CMD_COLS}",
                (str(backoff), f"nak: {reason}", row["id"]),
            )
            return (_row_to_dict(cur.fetchone()), "retry")


def cmd_stats() -> dict:
    """Command counts by status."""
    with get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, COUNT(*) AS n FROM commands GROUP BY status"
            )
            counts = {r["status"]: r["n"] for r in cur.fetchall()}
            return {
                "pending": counts.get("PENDING", 0),
                "sent": counts.get("SENT", 0),
                "acked": counts.get("ACKED", 0),
                "failed": counts.get("FAILED", 0),
                "superseded": counts.get("SUPERSEDED", 0),
            }
