/* KMC Mission Control — main app: WebSocket connection + data flow */

"use strict";

// Core-api is on a different port (8000). The web server proxies /api/*
// but WebSocket connects directly.
const CORE_API_HOST = window.location.hostname;
const CORE_API_PORT = "8000";
const WS_URL = `ws://${CORE_API_HOST}:${CORE_API_PORT}/ws/telemetry`;
const API_BASE = `/api`;  // proxied by web server

let ws = null;
let reconnectDelay = 1000;
let reconnectTimer = null;
let pingTimer = null;

function setStatus(status, text) {
    const el = document.getElementById("connection-status");
    const textEl = document.getElementById("status-text");
    el.className = "status " + status;
    textEl.textContent = text;
}

function connect() {
    setStatus("connecting", "Connecting...");
    console.log("Connecting to", WS_URL);

    ws = new WebSocket(WS_URL);

    ws.onopen = () => {
        setStatus("connected", "Live");
        reconnectDelay = 1000;
        console.log("WebSocket connected");
        // Send ping every 10s to keep connection alive
        pingTimer = setInterval(() => {
            if (ws && ws.readyState === WebSocket.OPEN) {
                ws.send("ping");
            }
        }, 10000);
    };

    ws.onmessage = (event) => {
        try {
            const msg = JSON.parse(event.data);
            if (msg.type === "reset") {
                // Server cleared telemetry (new boot or manual reset).
                // Clear local history so plots start fresh, and re-arm
                // the control sync so the dials/slider take the NEW
                // craft's state from its first telemetry samples.
                history.length = 0;
                controlsInitialized = false;
                controlsTouched = false;
                console.log("Reset received from server (boot:", msg.boot_id + ")");
                return;
            }
            if (msg.type === "command") {
                handleCommandEvent(msg);
                return;
            }
            if (msg.type === "chaos") {
                updateChaosFlags(msg);
                return;
            }
            if (msg.payload) {
                handleTelemetry(msg);
            }
        } catch (e) {
            console.error("Failed to parse WS message:", e, event.data);
        }
    };

    ws.onclose = (event) => {
        setStatus("disconnected", "Disconnected");
        console.log("WebSocket closed:", event.code, event.reason);
        if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
        scheduleReconnect();
    };

    ws.onerror = (e) => {
        console.error("WebSocket error:", e);
        setStatus("disconnected", "Error");
    };
}

function scheduleReconnect() {
    if (reconnectTimer) return;
    reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        reconnectDelay = Math.min(reconnectDelay * 2, 30000);
        connect();
    }, reconnectDelay);
}

function handleTelemetry(msg) {
    const payload = msg.payload;
    pushSample(msg);
    updateGauges(payload);
    updateSteeringUI(payload);
    syncControlsFromTelemetry(payload);
    updateFooterStats();
}

async function updateFooterStats() {
    try {
        const resp = await fetch(`${API_BASE}/stats`);
        if (resp.ok) {
            const stats = await resp.json();
            document.getElementById("footer-stats").textContent =
                `${stats.samples_received || 0} samples · ` +
                `${stats.ws_clients_connected || 0} clients · ` +
                `session ${stats.session_id?.substring(0, 8) || "---"}`;
        }
    } catch (e) {
        // Ignore stats errors
    }
}

// Fetch initial history on load
async function loadHistory() {
    try {
        const resp = await fetch(`${API_BASE}/telemetry/history?limit=3000`);
        if (resp.ok) {
            const data = await resp.json();
            // The WS server sends the latest sample immediately on
            // connect, and live samples may arrive while this fetch is
            // in flight. Pushing fetched samples blindly would put newer
            // samples before older ones (and duplicate the tail) — plots
            // would draw zigzag lines back through time. Merge instead:
            // sort by (boot, ut) — unique and monotonic per session —
            // and drop exact duplicates.
            const merged = [...history, ...data.samples];
            merged.sort((a, b) => {
                const pa = a.payload || {}, pb = b.payload || {};
                return ((pa.boot || 0) - (pb.boot || 0)) || ((pa.ut || 0) - (pb.ut || 0));
            });
            history.length = 0;
            for (const s of merged) {
                const p = s.payload || {};
                const prev = history.length ? history[history.length - 1].payload || {} : null;
                if (prev && prev.boot === p.boot && prev.ut === p.ut) continue;
                history.push(s);
            }
            while (history.length > MAX_HISTORY) history.shift();

            if (history.length > 0) {
                const latest = history[history.length - 1];
                if (latest.payload) {
                    updateGauges(latest.payload);
                    updateSteeringUI(latest.payload);
                    syncControlsFromTelemetry(latest.payload);
                }
            }
            console.log(`Loaded ${data.samples.length} historical samples`);
        }
    } catch (e) {
        console.warn("Failed to load history:", e);
    }
}

// ---- Command console + outbox (milestone 2) ----

function logConsole(text, cls = "") {
    const el = document.getElementById("cmd-console");
    if (!el) return;
    const line = document.createElement("div");
    if (cls) line.className = cls;
    const ts = new Date().toLocaleTimeString("en-GB");
    line.textContent = `${ts} ${text}`;
    el.prepend(line);
    while (el.children.length > 60) el.removeChild(el.lastChild);
}

async function enqueueCommand(body) {
    try {
        const resp = await fetch(`${API_BASE}/commands`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            logConsole(`ENQUEUE FAILED: ${err.detail || resp.status}`, "log-failed");
            return;
        }
        const row = await resp.json();
        // NB: no local "enqueued" log here — core-api broadcasts an
        // "enqueued" WS event which handleCommandEvent logs (avoids
        // duplicates and keeps all browser tabs in sync).
        refreshOutbox();
    } catch (e) {
        logConsole(`ENQUEUE ERROR: ${e.message}`, "log-failed");
    }
}

function handleCommandEvent(msg) {
    const c = msg.command || {};
    const sid = c.short_id || "?";
    switch (msg.event) {
        case "enqueued":
            logConsole(`enqueued ${c.verb} ${sid}`, "log-sent");
            break;
        case "sent":
            logConsole(`${c.verb} ${sid} → SENT (attempt ${c.attempts})`, "log-sent");
            break;
        case "acked":
            logConsole(`${c.verb} ${sid} → ACKED (attempt ${c.attempts})${msg.dup ? " [deduped at executor]" : ""}`, "log-acked");
            break;
        case "retry":
            logConsole(`${c.verb} ${sid} → retry (attempt ${c.attempts}) ${c.last_error || ""}`, "log-retry");
            break;
        case "failed":
            logConsole(`${c.verb} ${sid} → FAILED ${c.last_error || ""}`, "log-failed");
            break;
        case "recovered":
            logConsole(`${c.verb} ${sid} → recovered to PENDING (bridge loss)`, "log-retry");
            break;
        case "superseded":
            logConsole(`${c.verb} ${sid} → SUPERSEDED (newer ${c.verb} already ACKed — stale redelivery skipped)`, "log-retry");
            break;
    }
    refreshOutbox();
}

function fmtArgs(c) {
    const p = c.payload || {};
    if (c.verb === "GUIDE") {
        if (p.target === "HEADING") {
            let s = `HEADING ${p.heading} ${p.pitch}`;
            if (p.roll !== null && p.roll !== undefined) s += ` ${p.roll}`;
            return s;
        }
        return p.target || "";
    }
    if (c.verb === "THROTTLE") return String(p.value);
    return "";
}

function fmtTimeShort(iso) {
    if (!iso) return "---";
    const d = new Date(iso);
    return d.toLocaleTimeString("en-GB");
}

async function refreshOutbox() {
    try {
        const resp = await fetch(`${API_BASE}/commands?limit=15`);
        if (!resp.ok) return;
        const data = await resp.json();
        const tbody = document.getElementById("outbox-body");
        if (!tbody) return;
        if (data.commands.length === 0) {
            tbody.innerHTML = '<tr><td colspan="7" class="outbox-empty">No commands yet</td></tr>';
            return;
        }
        tbody.innerHTML = data.commands.map(c => `
            <tr>
                <td>${c.short_id}</td>
                <td>${c.verb}</td>
                <td>${fmtArgs(c)}</td>
                <td>${c.cmd_class}</td>
                <td class="status-${c.status}">${c.status}</td>
                <td>${c.attempts}</td>
                <td>${fmtTimeShort(c.updated_at)}</td>
            </tr>`).join("");
    } catch (e) {
        // Ignore refresh errors
    }
}

async function refreshOutboxStats() {
    try {
        const resp = await fetch(`${API_BASE}/stats`);
        if (!resp.ok) return;
        const s = await resp.json();
        const el = document.getElementById("outbox-stats");
        if (!el) return;
        // game_connected is only refreshed by bridge polls: while the
        // bridge is down it keeps its last value, so treat the vessel
        // link as DOWN whenever the bridge is not alive (state unknown).
        const link = (s.bridge_alive && s.game_connected) ? "vessel link UP" : "vessel link DOWN";
        const bridge = s.bridge_alive ? "bridge UP" : "bridge DOWN";
        el.innerHTML =
            `sent <b>${s.commands_sent || 0}</b> · ` +
            `acked <b>${s.commands_acked || 0}</b> · ` +
            `redeliveries <b>${s.redeliveries || 0}</b> · ` +
            `deduped <b>${s.deduped_at_executor || 0}</b> · ` +
            `failed <b>${s.commands_failed || 0}</b> · ` +
            `${bridge} · ${link}`;
    } catch (e) {
        // Ignore stats errors
    }
}

// ---- Chaos mode (PLAN 5.5) ----
// Demo instrument for the idempotent-delivery pattern: drop ACKs or
// commands and watch the outbox recover via redelivery + executor dedup.

async function postChaos(patch) {
    try {
        const resp = await fetch(`${API_BASE}/chaos`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(patch),
        });
        if (!resp.ok) return;
        updateChaosFlags(await resp.json());
        refreshChaosCounters();
    } catch (e) {
        // Ignore chaos errors
    }
}

function updateChaosFlags(c) {
    const active = [];
    if (c.drop_next_ack) active.push("drop-next-ACK");
    if (c.drop_next_command) active.push("drop-next-cmd");
    if (c.drop_ack_prob > 0) active.push("ACKs " + Math.round(c.drop_ack_prob * 100) + "%");
    const el = document.getElementById("chaos-flags");
    if (el) {
        el.textContent = active.length ? active.join(" · ") : "off";
        el.classList.toggle("armed", active.length > 0);
    }
    const sel = document.getElementById("chaos-prob");
    if (sel && c.drop_ack_prob !== undefined && c.drop_ack_prob !== null) {
        sel.value = String(c.drop_ack_prob);
    }
}

async function refreshChaosCounters() {
    try {
        const resp = await fetch(`${API_BASE}/stats`);
        if (!resp.ok) return;
        const s = await resp.json();
        const el = document.getElementById("chaos-counters");
        if (!el) return;
        el.innerHTML =
            `redeliveries <b>${s.redeliveries || 0}</b> · ` +
            `deduped <b>${s.deduped_at_executor || 0}</b><br>` +
            `acked <b>${s.commands_acked || 0}</b> · ` +
            `failed <b>${s.commands_failed || 0}</b> · ` +
            `naks <b>${s.naks || 0}</b>`;
    } catch (e) {
        // Ignore stats errors
    }
}

async function refreshChaos() {
    try {
        const resp = await fetch(`${API_BASE}/chaos`);
        if (!resp.ok) return;
        updateChaosFlags(await resp.json());
    } catch (e) {
        // Ignore chaos errors
    }
    refreshChaosCounters();
}

// ---- Steering mode indicator ----

function updateSteeringUI(p) {
    const mode = (p && p.steering) || "NONE";
    const label = document.getElementById("steer-mode");
    if (label) {
        label.textContent = mode;
        label.classList.toggle("fma-on", mode !== "NONE");
    }
    document.querySelectorAll(".cmd-guide[data-target]").forEach(btn => {
        btn.classList.toggle("active", btn.dataset.target === mode);
    });
}

// ---- One-time control sync from telemetry ----
// On page load the command dials and throttle slider would otherwise
// show hardcoded defaults (90°/45°/0°, 0%). The first telemetry sample
// with real data initializes them from the actual in-game state, so a
// reloaded UI mid-flight shows the real attitude and throttle.
// Skipped once the user has touched a control (their input wins).

let controlsInitialized = false;
let controlsTouched = false;

function syncControlsFromTelemetry(p) {
    if (controlsInitialized || controlsTouched || !p) return;
    const hasAtt = p.heading !== null && p.heading !== undefined &&
                   p.pitch !== null && p.pitch !== undefined;
    const hasThr = p.throttle !== null && p.throttle !== undefined;
    // When the executor holds a HEADING lock, the dials represent the
    // COMMANDED target (cmd_h/p/r) — the actual attitude may still be
    // slewing toward it. Otherwise they show the actual attitude.
    const hasCmd = p.steering === "HEADING" &&
        p.cmd_h !== null && p.cmd_h !== undefined &&
        p.cmd_p !== null && p.cmd_p !== undefined;
    if (!hasAtt && !hasThr && !hasCmd) return;  // wait for real data
    controlsInitialized = true;

    if (hasCmd) {
        cmdDial.heading = ((Math.round(p.cmd_h) % 360) + 360) % 360;
        cmdDial.pitch = Math.max(-90, Math.min(90, Math.round(p.cmd_p)));
        if (p.cmd_r !== null && p.cmd_r !== undefined) {
            cmdDial.roll = Math.max(-180, Math.min(180, Math.round(p.cmd_r)));
        }
    } else if (hasAtt) {
        cmdDial.heading = ((Math.round(p.heading) % 360) + 360) % 360;
        cmdDial.pitch = Math.max(-90, Math.min(90, Math.round(p.pitch)));
        if (p.roll !== null && p.roll !== undefined) {
            cmdDial.roll = Math.max(-180, Math.min(180, Math.round(p.roll)));
        }
    }
    if (hasThr) {
        const slider = document.getElementById("in-throttle");
        const lbl = document.getElementById("lbl-throttle");
        if (slider) {
            slider.value = String(Math.round(p.throttle * 100));
            if (lbl) lbl.textContent = slider.value + "%";
        }
    }
    drawDials();
}

// ---- Auto-send (debounced) for throttle slider + attitude dials ----

const AUTO_SEND_MS = 400;
let throttleTimer = null;
let dialTimer = null;

function scheduleThrottleSend(value) {
    if (throttleTimer) clearTimeout(throttleTimer);
    throttleTimer = setTimeout(() => {
        throttleTimer = null;
        enqueueCommand({ verb: "THROTTLE", value: value });
    }, AUTO_SEND_MS);
}

function scheduleDialSend() {
    if (dialTimer) clearTimeout(dialTimer);
    dialTimer = setTimeout(() => {
        dialTimer = null;
        enqueueCommand({
            verb: "GUIDE",
            target: "HEADING",
            heading: cmdDial.heading,
            pitch: cmdDial.pitch,
            roll: cmdDial.roll,
        });
    }, AUTO_SEND_MS);
}

// ---- Attitude dials (heading / pitch / roll) ----
// Angle convention on all dials: a = degrees clockwise from top (0..360).
//   HDG:   heading = a                        (N=0, E=90, S=180, W=270)
//   PITCH: pitch = a<=180 ? 90-a : a-270      (+90 top, 0 at 3/9 o'clock, -90 bottom)
//   ROLL:  roll  = a<=180 ? a : a-360         (0 top, clockwise positive, ±180 bottom)

function dialAngleFromEvent(canvas, evt) {
    const rect = canvas.getBoundingClientRect();
    const dx = evt.clientX - rect.left - rect.width / 2;
    const dy = evt.clientY - rect.top - rect.height / 2;
    let a = Math.atan2(dx, -dy) * 180 / Math.PI;
    if (a < 0) a += 360;
    return a;
}

function setDialFromAngle(which, a) {
    if (which === "heading") {
        cmdDial.heading = Math.round(a) % 360;
    } else if (which === "pitch") {
        const p = a <= 180 ? 90 - a : a - 270;
        cmdDial.pitch = Math.max(-90, Math.min(90, Math.round(p)));
    } else if (which === "roll") {
        const r = a <= 180 ? a : a - 360;
        cmdDial.roll = Math.max(-180, Math.min(180, Math.round(r)));
    }
}

// value -> needle angle (clockwise from top)
function dialNeedleAngle(which, value) {
    if (which === "heading") return value;
    if (which === "pitch") return 90 - value;       // +90 -> top, 0 -> right, -90 -> bottom
    return value < 0 ? value + 360 : value;          // roll
}

const DIAL_CFG = {
    heading: {
        canvasId: "dial-hdg",
        marks: [
            { a: 0, label: "N", major: true }, { a: 90, label: "E", major: true },
            { a: 180, label: "S", major: true }, { a: 270, label: "W", major: true },
        ],
        minorEvery: 15,
        majorEvery: 45,
        format: (v) => String(v) + "°",
    },
    pitch: {
        canvasId: "dial-pitch",
        marks: [
            { a: 0, label: "+90", major: true }, { a: 90, label: "0", major: true },
            { a: 180, label: "-90", major: true }, { a: 270, label: "0", major: true },
        ],
        minorEvery: 15,
        majorEvery: 45,
        format: (v) => (v > 0 ? "+" : "") + v + "°",
    },
    roll: {
        canvasId: "dial-roll",
        marks: [
            { a: 0, label: "0", major: true }, { a: 90, label: "+90", major: true },
            { a: 180, label: "180", major: true }, { a: 270, label: "-90", major: true },
        ],
        minorEvery: 30,
        majorEvery: 90,
        format: (v) => (v > 0 ? "+" : "") + v + "°",
    },
};

function drawDial(which) {
    const cfg = DIAL_CFG[which];
    const canvas = document.getElementById(cfg.canvasId);
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    const cx = w / 2, cy = h / 2;
    const R = Math.min(w, h) / 2 - 12;
    const value = cmdDial[which];

    // Face
    ctx.fillStyle = "#0d1117";
    ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "#30363d"; ctx.lineWidth = 2; ctx.stroke();

    // Tick marks
    for (let a = 0; a < 360; a += cfg.minorEvery) {
        const isMajor = a % cfg.majorEvery === 0;
        const rad = a * Math.PI / 180;
        const sin = Math.sin(rad), cos = Math.cos(rad);
        const rOut = R - 3;
        const rIn = R - (isMajor ? 11 : 7);
        ctx.strokeStyle = isMajor ? "#8b949e" : "#30363d";
        ctx.lineWidth = isMajor ? 2 : 1;
        ctx.beginPath();
        ctx.moveTo(cx + rIn * sin, cy - rIn * cos);
        ctx.lineTo(cx + rOut * sin, cy - rOut * cos);
        ctx.stroke();
    }

    // Labels
    ctx.fillStyle = "#8b949e";
    ctx.font = "bold 10px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    cfg.marks.forEach(m => {
        const rad = m.a * Math.PI / 180;
        const r = R - 22;
        ctx.fillText(m.label, cx + r * Math.sin(rad), cy - r * Math.cos(rad));
    });

    // Needle
    const na = dialNeedleAngle(which, value) * Math.PI / 180;
    ctx.strokeStyle = "#58a6ff";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(cx - 8 * Math.sin(na), cy + 8 * Math.cos(na));
    ctx.lineTo(cx + (R - 16) * Math.sin(na), cy - (R - 16) * Math.cos(na));
    ctx.stroke();
    ctx.fillStyle = "#58a6ff";
    ctx.beginPath(); ctx.arc(cx, cy, 4, 0, Math.PI * 2); ctx.fill();

    // Value readout
    ctx.fillStyle = "#e6edf3";
    ctx.font = "bold 12px sans-serif";
    ctx.fillText(cfg.format(value), cx, cy + R * 0.55);
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
}

function drawDials() {
    drawDial("heading");
    drawDial("pitch");
    drawDial("roll");
}

function wireDial(which) {
    const cfg = DIAL_CFG[which];
    const canvas = document.getElementById(cfg.canvasId);
    if (!canvas) return;
    let dragging = false;

    const apply = (evt) => {
        controlsTouched = true;
        setDialFromAngle(which, dialAngleFromEvent(canvas, evt));
        drawDials();
        scheduleDialSend();
    };

    canvas.addEventListener("mousedown", (evt) => {
        dragging = true;
        apply(evt);
        evt.preventDefault();
    });
    window.addEventListener("mousemove", (evt) => {
        if (dragging) apply(evt);
    });
    window.addEventListener("mouseup", () => { dragging = false; });
}

function wireCommandButtons() {
    const on = (id, fn) => {
        const el = document.getElementById(id);
        if (el) el.addEventListener("click", fn);
    };
    on("btn-stage", () => enqueueCommand({ verb: "STAGE" }));
    on("btn-abort", () => enqueueCommand({ verb: "ABORT" }));
    document.querySelectorAll(".cmd-guide[data-target]").forEach(btn => {
        btn.addEventListener("click", () => {
            // PROGRADE/RETROGRADE follow the navball frame mode (KSP-style):
            // in SURFACE mode the executor locks to the surface-frame
            // velocity vector via the SURF* targets.
            let target = btn.dataset.target;
            if (navMode === "SURFACE" && target === "PROGRADE") target = "SURFPROGRADE";
            if (navMode === "SURFACE" && target === "RETROGRADE") target = "SURFRETROGRADE";
            enqueueCommand({ verb: "GUIDE", target: target });
        });
    });

    // Throttle slider: auto-send (debounced) on change, no SET button
    const slider = document.getElementById("in-throttle");
    const lbl = document.getElementById("lbl-throttle");
    if (slider && lbl) {
        slider.addEventListener("input", () => {
            controlsTouched = true;
            lbl.textContent = slider.value + "%";
            scheduleThrottleSend(parseFloat(slider.value) / 100);
        });
    }

    // Attitude dials: drag to set, auto-send (debounced)
    wireDial("heading");
    wireDial("pitch");
    wireDial("roll");
    drawDials();

    // Chaos panel (PLAN 5.5)
    on("chaos-drop-ack", () => postChaos({ drop_next_ack: true }));
    on("chaos-drop-cmd", () => postChaos({ drop_next_command: true }));
    const probSel = document.getElementById("chaos-prob");
    if (probSel) {
        probSel.addEventListener("change", () => {
            postChaos({ drop_ack_prob: parseFloat(probSel.value) });
        });
    }
}

// ---- Navball frame mode toggle (KSP-style ORBIT/SURFACE) ----
// Switches the prograde/retrograde markers and the velocity tape
// between the orbital and surface frames. Persisted in localStorage.

function wireNavMode() {
    const btn = document.getElementById("nav-mode");
    if (!btn) return;
    const upd = () => { btn.textContent = "NAV: " + navMode; };
    upd();
    btn.addEventListener("click", () => {
        navMode = navMode === "ORBIT" ? "SURFACE" : "ORBIT";
        try { localStorage.setItem("kmc_nav_mode", navMode); } catch (e) {}
        upd();
        redrawAllPlots();
    });
}

// Start
document.addEventListener("DOMContentLoaded", () => {
    loadHistory();
    connect();
    updateFooterStats();
    setInterval(updateFooterStats, 5000);
    wireCommandButtons();
    wireNavMode();
    refreshOutbox();
    refreshOutboxStats();
    setInterval(refreshOutbox, 5000);
    setInterval(refreshOutboxStats, 5000);
    refreshChaos();
    setInterval(refreshChaos, 2000);
    logConsole("command console ready");
});
