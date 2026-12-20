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

// Start
document.addEventListener("DOMContentLoaded", () => {
    loadHistory();
    connect();
    updateFooterStats();
    setInterval(updateFooterStats, 5000);
});
