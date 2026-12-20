"""
KMC core-api — FastAPI backend.

Telemetry + command outbox (Pattern A — durable outbox + idempotent
delivery, PLAN.md section 5):
- POST /api/telemetry       — ingest from bridge
- GET  /api/telemetry/latest — most recent sample
- GET  /api/telemetry/history — recent samples (for trajectory plots)
- POST /api/telemetry/reset — clear all telemetry (manual)
- POST /api/commands        — enqueue a command (outbox)
- GET  /api/commands        — list outbox rows
- GET  /api/bridge/poll     — bridge heartbeat + pick up SENT commands
- POST /api/bridge/ack      — bridge reports ACK/NAK from the executor
- POST /api/chaos           — arm/disarm chaos flags (PLAN 5.5)
- GET  /api/chaos           — current chaos flags
- GET  /api/health          — health check
- GET  /api/stats           — ingestion + command stats
- WS   /ws/telemetry        — live broadcast to frontend (telemetry,
                              resets, command transitions)
"""

import asyncio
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
from dispatcher import Dispatcher
from session import detect_session_break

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

# Game UT of the last ingested sample — used to detect game-clock
# rewinds (revert/save load) when the boot id collides.
last_ingested_ut: float | None = None

# Counters
stats = {
    "samples_received": 0,
    "samples_stored": 0,
    "samples_dropped": 0,
    "ws_clients_connected": 0,
    "bridge_posts": 0,
}

# Command dispatcher (Pattern A outbox state machine)
# ACK_TIMEOUT: seconds to wait for the executor ACK before retrying (default 5.0)
dispatcher = Dispatcher(store=db, ack_timeout=float(os.getenv("ACK_TIMEOUT", "5.0")))

# Chaos mode state (PLAN 5.5) — in-memory demo instrument. Flags ride
# to the bridge in the poll response; one-shot flags stay set until the
# bridge consumes them and POSTs the clear back (accurate UI state).
chaos = {
    "drop_next_ack": False,      # one-shot: bridge swallows the next ACK
    "drop_next_command": False,  # one-shot: bridge skips typing the next command
    "drop_ack_prob": 0.0,        # persistent: probability of dropping each ACK
}


def build_line(row: dict) -> str:
    """Build the terminal order line for a command row: <VERB> <id> [args]."""
    verb = row["verb"]
    sid = row["short_id"]
    p = row["payload"] or {}
    if verb in ("STAGE", "ABORT"):
        return f"{verb} {sid}"
    if verb == "GUIDE":
        target = p.get("target", "")
        if target == "HEADING":
            h = p.get("heading", 0)
            pi = p.get("pitch", 0)
            h = int(h) if float(h).is_integer() else h
            pi = int(pi) if float(pi).is_integer() else pi
            if "roll" in p:
                r = p["roll"]
                r = int(r) if float(r).is_integer() else r
                return f"GUIDE {sid} HEADING {h} {pi} {r}"
            return f"GUIDE {sid} HEADING {h} {pi}"
        return f"GUIDE {sid} {target}"
    if verb == "THROTTLE":
        v = p.get("value", 0)
        v = int(v) if float(v).is_integer() else v
        return f"THROTTLE {sid} {v}"
    return f"{verb} {sid}"


@asynccontextmanager
async def lifespan(app: FastAPI):
    global last_ingested_ut
    log.info("Starting core-api, session_id=%s", SESSION_ID)
    db.init_pool()
    # Initialize the rewind detector from the last stored sample so a
    # game-clock rewind that happened while core-api was down is still
    # detected on the next ingest.
    row = db.get_latest_telemetry()
    if row and isinstance(row.get("payload"), dict):
        last_ingested_ut = row["payload"].get("ut")
        log.info("Rewind detector initialized at ut=%s", last_ingested_ut)
    # Recovery: rows stuck in SENT from a previous run return to PENDING.
    recovered = db.cmd_recover_sent()
    if recovered:
        log.info("Recovered %d SENT rows to PENDING on startup", len(recovered))
    task = asyncio.create_task(dispatcher_loop())
    yield
    task.cancel()
    db.close_pool()
    log.info("core-api shutdown")


async def dispatcher_loop() -> None:
    """Background task: run the outbox state machine every 500 ms."""
    while True:
        try:
            events = dispatcher.tick()
            for ev in events:
                await broadcast_to_ws({"type": "command", **ev})
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error("Dispatcher error: %s", e, exc_info=True)
        await asyncio.sleep(0.5)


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
    steering: str | None = None
    cmd_h: float | None = None   # last commanded HEADING target (executor lock)
    cmd_p: float | None = None
    cmd_r: float | None = None
    ta: float | None = None
    prog_x: float | None = None
    prog_y: float | None = None
    prog_z: float | None = None
    surf_x: float | None = None  # surface-frame prograde (KSP SURFACE mode)
    surf_y: float | None = None
    surf_z: float | None = None
    axes: list[list[float]] | None = None  # ship right/up/forward, world frame (navball projection)
    ref: list[list[float]] | None = None   # horizontal north/east/local up, world frame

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
    cmd_stats = {}
    try:
        cmd_stats = db.cmd_stats()
    except Exception as e:
        cmd_stats = {"error": str(e)}
    return {
        **stats,
        **db_stats,
        **dispatcher.counters,
        "commands": cmd_stats,
        "bridge_alive": dispatcher.bridge_alive(),
        "game_connected": dispatcher.game_connected,
        "session_id": SESSION_ID,
    }


async def _reset_session(boot_str: str, reason: str) -> None:
    """Clear all telemetry and notify WS clients of a new session."""
    global latest_sample
    deleted = db.clear_telemetry()
    log.info("%s. Cleared %d samples.", reason, deleted)
    # Reset in-memory state and counters
    latest_sample = None
    stats["samples_received"] = 1  # the triggering sample
    stats["samples_stored"] = 0
    # Notify WS clients to clear their local history
    await broadcast_to_ws({"type": "reset", "boot_id": boot_str})


@app.post("/api/telemetry", response_model=TelemetryResponse)
async def ingest_telemetry(sample: TelemetrySample):
    """Ingest a telemetry sample from the bridge.

    Detects session breaks via the `boot` field (unique per script
    start) and via game-clock rewinds (revert/save load with a
    colliding boot id). On a break, all previous telemetry is cleared
    and a reset event is broadcast to WebSocket clients.
    """
    global latest_sample, last_ingested_ut
    stats["samples_received"] += 1
    stats["bridge_posts"] += 1

    payload = sample.model_dump(exclude_none=True)
    payload["_received_at"] = datetime.now(timezone.utc).isoformat()

    # --- Session-break detection ---
    boot_id = payload.get("boot")
    if boot_id is not None:
        boot_str = str(int(boot_id))
        try:
            stored_boot = db.get_meta("boot_id")
            reason = detect_session_break(
                stored_boot, boot_str, last_ingested_ut, payload.get("ut")
            )
            if reason is not None:
                await _reset_session(boot_str, reason)
            db.set_meta("boot_id", boot_str)
            if payload.get("ut") is not None:
                last_ingested_ut = payload["ut"]
        except Exception as e:
            log.error("Session-break detection failed: %s", e)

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


# ---- Command outbox (Pattern A) ----

GUIDE_TARGETS = {"PROGRADE", "RETROGRADE", "UP", "KILL", "HEADING",
                 "SURFPROGRADE", "SURFRETROGRADE"}


class CommandRequest(BaseModel):
    """Request to enqueue a command. Validation per PLAN.md 4.3."""
    verb: str
    target: str | None = None       # GUIDE: PROGRADE|RETROGRADE|UP|KILL|HEADING|SURFPROGRADE|SURFRETROGRADE
    heading: float | None = None    # GUIDE HEADING: compass 0-360
    pitch: float | None = None      # GUIDE HEADING: pitch above horizon, degrees — unclamped (full range)
    roll: float | None = None       # GUIDE HEADING: roll, clamped [-180, 180]
    value: float | None = None      # THROTTLE: 0..1


class AckRequest(BaseModel):
    """ACK/NAK report from the bridge."""
    short_id: str
    dup: bool = False               # executor deduped a redelivery
    nak: str | None = None          # NAK reason (empty = ACK)


@app.post("/api/commands")
async def enqueue_command(req: CommandRequest):
    """Enqueue a command in the outbox (status PENDING).

    The dispatcher delivers it when the bridge reports the game link up.
    """
    verb = req.verb.upper()
    payload: dict = {}

    if verb in ("STAGE", "ABORT"):
        cmd_class = "event"
    elif verb == "GUIDE":
        cmd_class = "state"
        target = (req.target or "").upper()
        if target not in GUIDE_TARGETS:
            raise HTTPException(400, f"GUIDE target must be one of {sorted(GUIDE_TARGETS)}")
        payload["target"] = target
        if target == "HEADING":
            if req.heading is None or req.pitch is None:
                raise HTTPException(400, "GUIDE HEADING requires heading and pitch")
            h = min(max(req.heading, 0.0), 360.0)
            # Pitch unclamped — full range per user request 2026-12-20
            # (authorized deviation from PLAN 4.3's [-10, 90] clamp).
            p = req.pitch
            payload["heading"] = h
            payload["pitch"] = p
            if req.roll is not None:
                payload["roll"] = min(max(req.roll, -180.0), 180.0)
    elif verb == "THROTTLE":
        cmd_class = "state"
        if req.value is None:
            raise HTTPException(400, "THROTTLE requires value")
        payload["value"] = min(max(req.value, 0.0), 1.0)
    else:
        raise HTTPException(400, f"Unknown verb {verb!r} (STAGE|ABORT|GUIDE|THROTTLE)")

    short_id = uuid.uuid4().hex[:8]
    row = db.cmd_insert(short_id, verb, payload, cmd_class)
    log.info("Enqueued %s %s (%s)", verb, short_id, cmd_class)
    await broadcast_to_ws({"type": "command", "event": "enqueued", "command": row})
    return row


@app.get("/api/commands")
def list_commands(limit: int = 50):
    """List outbox rows, newest first."""
    limit = min(max(limit, 1), 500)
    rows = db.cmd_list(limit)
    return {"commands": rows, "count": len(rows)}


class ChaosRequest(BaseModel):
    """Chaos arming request (PLAN 5.5). All fields optional."""
    drop_next_ack: bool | None = None
    drop_next_command: bool | None = None
    drop_ack_prob: float | None = None


@app.post("/api/chaos")
async def set_chaos(req: ChaosRequest):
    """Arm/disarm chaos flags; broadcast the new state to WS clients."""
    if req.drop_next_ack is not None:
        chaos["drop_next_ack"] = req.drop_next_ack
        log.info("CHAOS armed: drop_next_ack=%s", req.drop_next_ack)
    if req.drop_next_command is not None:
        chaos["drop_next_command"] = req.drop_next_command
        log.info("CHAOS armed: drop_next_command=%s", req.drop_next_command)
    if req.drop_ack_prob is not None:
        chaos["drop_ack_prob"] = min(max(req.drop_ack_prob, 0.0), 1.0)
        log.info("CHAOS armed: drop_ack_prob=%.2f", chaos["drop_ack_prob"])
    await broadcast_to_ws({"type": "chaos", **chaos})
    return {"status": "ok", **chaos}


@app.get("/api/chaos")
def get_chaos():
    """Current chaos flags (for the UI panel)."""
    return dict(chaos)


@app.get("/api/bridge/poll")
async def bridge_poll(game_connected: bool = False):
    """Bridge heartbeat + pickup point for SENT commands.

    The bridge polls every ~300 ms. game_connected reports whether the
    telnet link is attached AND telemetry is flowing (executor running).
    Returns SENT rows with the exact order line to type, plus the
    current chaos flags (PLAN 5.5).
    """
    dispatcher.note_poll(game_connected)
    rows = db.cmd_sent_rows()
    # Chaos flags ride along (PLAN 5.5). One-shots stay set until the
    # bridge consumes them and POSTs the clear back — keeps the server
    # and UI state accurate during the demo.
    return {
        "commands": [
            {
                "short_id": r["short_id"],
                "attempts": r["attempts"],
                "line": build_line(r),
            }
            for r in rows
        ],
        "chaos": dict(chaos),
    }


@app.post("/api/bridge/ack")
async def bridge_ack(req: AckRequest):
    """Bridge reports an ACK or NAK from the executor."""
    if req.nak:
        ev = dispatcher.handle_nak(req.short_id, req.nak)
    else:
        ev = dispatcher.handle_ack(req.short_id, dup=req.dup)
    if ev is None:
        raise HTTPException(404, f"command {req.short_id} not in SENT status")
    await broadcast_to_ws({"type": "command", **ev})
    return {"status": "ok", "event": ev["event"]}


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
