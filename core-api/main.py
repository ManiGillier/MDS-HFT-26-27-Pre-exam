"""
KMC core-api — FastAPI backend.

Telemetry-only milestone:
- POST /api/telemetry       — ingest from bridge
- GET  /api/telemetry/latest — most recent sample
- GET  /api/telemetry/history — recent samples (for trajectory plots)
- GET  /api/health           — health check
- GET  /api/stats            — ingestion stats
- WS   /ws/telemetry         — live broadcast to frontend

The outbox/dispatcher (Pattern A) comes in milestone 2.
"""

import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

import db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("core-api")

# Current flight session — generated on startup, returned to bridge
# so all telemetry from one bridge run shares a session_id.
SESSION_ID = str(uuid.uuid4())

# Connected WebSocket clients for live broadcast
ws_clients: set[WebSocket] = set()

# In-memory latest sample (fast path, no DB round-trip)
latest_sample: dict | None = None

# Counters
stats = {
    "samples_received": 0,
    "samples_stored": 0,
    "samples_dropped": 0,
    "ws_clients_connected": 0,
    "bridge_posts": 0,
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("Starting core-api, session_id=%s", SESSION_ID)
    db.init_pool()
    yield
    db.close_pool()
    log.info("core-api shutdown")


app = FastAPI(
    title="KMC Core API",
    description="kOS Mission Control — telemetry ingestion and broadcast",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS: allow the web frontend (localhost:8080) to call this API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8080", "http://127.0.0.1:8080"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class TelemetrySample(BaseModel):
    """Telemetry payload from the executor via the bridge.

    All fields optional — the executor may not be able to provide
    every field depending on vessel state (e.g., no orbit when landed).
    """
    ut: float | None = None
    boot: float | None = None
    met: float | None = None
    alt_asl: float | None = None
    alt_agl: float | None = None
    vel_orbit: float | None = None
    vel_surface: float | None = None
    vel_vert: float | None = None
    apo: float | None = None
    peri: float | None = None
    incl: float | None = None
    ecc: float | None = None
    lat: float | None = None
    lon: float | None = None
    throttle: float | None = None
    stage: int | None = None
    status: str | None = None
    mass: float | None = None
    thrust: float | None = None
    q: float | None = None
    dv_total: float | None = None
    dv_stage: float | None = None
    dv_total_vac: float | None = None
    fuel: float | None = None
    fuel_max: float | None = None
    oxidizer: float | None = None
    oxidizer_max: float | None = None
    solid_fuel: float | None = None
    solid_fuel_max: float | None = None
    g_force: float | None = None
    has_atm: str | None = None

    class Config:
        extra = "allow"  # accept fields we don't know about yet


class TelemetryResponse(BaseModel):
    seq: int
    session_id: str
    received_at: str


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "session_id": SESSION_ID,
        "version": "0.1.0",
    }


@app.get("/api/stats")
def get_stats():
    db_stats = {}
    try:
        db_stats = db.get_stats()
    except Exception as e:
        db_stats = {"error": str(e)}
    return {**stats, **db_stats, "session_id": SESSION_ID}


@app.post("/api/telemetry", response_model=TelemetryResponse)
async def ingest_telemetry(sample: TelemetrySample):
    """Ingest a telemetry sample from the bridge.

    Detects executor restarts via the `boot` field (unique per script
    start). When the boot_id changes, all previous telemetry is cleared
    and a reset event is broadcast to WebSocket clients.
    """
    global latest_sample
    stats["samples_received"] += 1
    stats["bridge_posts"] += 1

    payload = sample.model_dump(exclude_none=True)
    payload["_received_at"] = datetime.now(timezone.utc).isoformat()

    # --- Boot change detection: reset on executor restart ---
    boot_id = payload.get("boot")
    if boot_id is not None:
        boot_str = str(int(boot_id))
        try:
            stored_boot = db.get_meta("boot_id")
            if stored_boot is not None and stored_boot != boot_str:
                deleted = db.clear_telemetry()
                log.info(
                    "New boot detected (%s -> %s). Cleared %d samples.",
                    stored_boot, boot_str, deleted,
                )
                # Reset in-memory state and counters
                latest_sample = None
                stats["samples_received"] = 1  # this sample
                stats["samples_stored"] = 0
                # Notify WS clients to clear their local history
                await broadcast_to_ws({"type": "reset", "boot_id": boot_str})
            db.set_meta("boot_id", boot_str)
        except Exception as e:
            log.error("Boot detection failed: %s", e)

    # Store in Postgres (sync call, runs in thread pool via FastAPI)
    try:
        seq = db.insert_telemetry(SESSION_ID, payload)
        stats["samples_stored"] += 1
    except Exception as e:
        log.error("Failed to store telemetry: %s", e)
        stats["samples_dropped"] += 1
        seq = -1

    # Update in-memory latest
    latest_sample = {
        "seq": seq,
        "session_id": SESSION_ID,
        "received_at": payload["_received_at"],
        "payload": payload,
    }

    # Broadcast to WebSocket clients
    await broadcast_to_ws(latest_sample)

    return TelemetryResponse(
        seq=seq,
        session_id=SESSION_ID,
        received_at=payload["_received_at"],
    )


@app.get("/api/telemetry/latest")
def get_latest():
    """Get the most recent telemetry sample."""
    if latest_sample:
        return latest_sample
    row = db.get_latest_telemetry(SESSION_ID)
    if row:
        return row
    raise HTTPException(status_code=404, detail="No telemetry yet")


@app.get("/api/telemetry/history")
def get_history(limit: int = 300):
    """Get recent telemetry history, oldest first."""
    limit = min(max(limit, 1), 5000)
    rows = db.get_telemetry_history(limit=limit, session_id=SESSION_ID)
    return {"samples": rows, "count": len(rows)}


@app.post("/api/telemetry/reset")
async def manual_reset():
    """Manually clear all telemetry data and notify WS clients."""
    global latest_sample
    deleted = db.clear_telemetry()
    latest_sample = None
    stats["samples_received"] = 0
    stats["samples_stored"] = 0
    stats["samples_dropped"] = 0
    await broadcast_to_ws({"type": "reset", "boot_id": "manual"})
    log.info("Manual reset: cleared %d samples", deleted)
    return {"status": "ok", "deleted": deleted}


@app.websocket("/ws/telemetry")
async def websocket_telemetry(ws: WebSocket):
    """WebSocket endpoint for live telemetry broadcast."""
    await ws.accept()
    ws_clients.add(ws)
    stats["ws_clients_connected"] += 1
    log.info("WS client connected (%d total)", len(ws_clients))

    # Send latest sample immediately if we have one
    if latest_sample:
        try:
            await ws.send_json(latest_sample)
        except Exception:
            pass

    try:
        while True:
            # Wait for any message from client (used as keepalive/ping).
            # The frontend sends periodic pings to keep the connection alive.
            # If the client disconnects, receive_text raises WebSocketDisconnect.
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_text("pong")
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.warning("WS error: %s", e)
    finally:
        ws_clients.discard(ws)
        log.info("WS client disconnected (%d total)", len(ws_clients))


async def broadcast_to_ws(message: dict) -> None:
    """Send a message to all connected WebSocket clients."""
    disconnected = set()
    for ws in list(ws_clients):
        try:
            await ws.send_json(message)
        except Exception:
            disconnected.add(ws)
    for ws in disconnected:
        ws_clients.discard(ws)
