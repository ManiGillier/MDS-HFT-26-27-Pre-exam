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
