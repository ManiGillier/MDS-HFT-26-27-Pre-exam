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
                // Clear local history so plots start fresh.
                history.length = 0;
                console.log("Reset received from server (boot:", msg.boot_id + ")");
                return;
            }
            if (msg.type === "command") {
                handleCommandEvent(msg);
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
        const resp = await fetch(`${API_BASE}/telemetry/history?limit=300`);
        if (resp.ok) {
            const data = await resp.json();
            for (const sample of data.samples) {
                pushSample(sample);
            }
            if (data.samples.length > 0) {
                const latest = data.samples[data.samples.length - 1];
                if (latest.payload) {
                    updateGauges(latest.payload);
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
    }
    refreshOutbox();
}

function fmtArgs(c) {
    const p = c.payload || {};
    if (c.verb === "GUIDE") {
        if (p.target === "HEADING") return `HEADING ${p.heading} ${p.pitch}`;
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
        const link = s.game_connected ? "vessel link UP" : "vessel link DOWN";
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

function wireCommandButtons() {
    const on = (id, fn) => {
        const el = document.getElementById(id);
        if (el) el.addEventListener("click", fn);
    };
    on("btn-stage", () => enqueueCommand({ verb: "STAGE" }));
    on("btn-abort", () => enqueueCommand({ verb: "ABORT" }));
    on("btn-heading", () => {
        const h = parseFloat(document.getElementById("in-heading").value);
        const p = parseFloat(document.getElementById("in-pitch").value);
        if (isNaN(h) || isNaN(p)) {
            logConsole("HEADING requires numeric heading + pitch", "log-failed");
            return;
        }
        enqueueCommand({ verb: "GUIDE", target: "HEADING", heading: h, pitch: p });
    });
    on("btn-throttle", () => {
        const v = parseFloat(document.getElementById("in-throttle").value) / 100;
        enqueueCommand({ verb: "THROTTLE", value: v });
    });
    document.querySelectorAll(".cmd-guide[data-target]").forEach(btn => {
        btn.addEventListener("click", () => {
            enqueueCommand({ verb: "GUIDE", target: btn.dataset.target });
        });
    });
    const slider = document.getElementById("in-throttle");
    const lbl = document.getElementById("lbl-throttle");
    if (slider && lbl) {
        slider.addEventListener("input", () => {
            lbl.textContent = slider.value + "%";
        });
    }
}

// Start
document.addEventListener("DOMContentLoaded", () => {
    loadHistory();
    connect();
    updateFooterStats();
    setInterval(updateFooterStats, 5000);
    wireCommandButtons();
    refreshOutbox();
    refreshOutboxStats();
    setInterval(refreshOutbox, 5000);
    setInterval(refreshOutboxStats, 5000);
    logConsole("command console ready");
});
