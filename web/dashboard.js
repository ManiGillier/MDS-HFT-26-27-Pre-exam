/* KMC Dashboard — canvas plotting and gauge updates */

"use strict";

// ---- Data buffer ----
const MAX_HISTORY = 600;  // keep last 10 minutes at 1 Hz
const history = [];

function pushSample(sample) {
    history.push(sample);
    if (history.length > MAX_HISTORY) {
        history.shift();
    }
}

// ---- Formatting helpers ----

function fmt(value, decimals = 1, suffix = "") {
    if (value === null || value === undefined || isNaN(value)) return "---";
    if (value === -1) return "---";
    return value.toFixed(decimals) + suffix;
}

function fmtTime(seconds) {
    if (seconds === null || seconds === undefined || isNaN(seconds)) return "--:--:--";
    const s = Math.floor(seconds % 60);
    const m = Math.floor((seconds / 60) % 60);
    const h = Math.floor(seconds / 3600);
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function fmtBig(value) {
    if (value === null || value === undefined || isNaN(value) || value === -1) return "---";
    if (value >= 1000000) return (value / 1000000).toFixed(2) + "M";
    if (value >= 10000) return (value / 1000).toFixed(1) + "k";
    return value.toFixed(0);
}

// ---- DOM updates ----

function updateGauges(p) {
    // Status bar
    document.getElementById("t-met").textContent = fmtTime(p.met);
    document.getElementById("t-status").textContent = p.status || "---";
    document.getElementById("t-stage").textContent = p.stage ?? "-";
    document.getElementById("t-throttle").textContent = fmt(p.throttle, 0) + "%";

    // Throttle as percentage
    if (p.throttle !== null && p.throttle !== undefined) {
        document.getElementById("t-throttle").textContent = Math.round(p.throttle * 100) + "%";
    }

    // Primary gauges
    document.getElementById("g-alt-asl").textContent = fmtBig(p.alt_asl);
    document.getElementById("g-alt-agl").textContent = fmtBig(p.alt_agl);
    document.getElementById("g-vel-orbit").textContent = fmt(p.vel_orbit, 1);
    document.getElementById("g-vel-surface").textContent = fmt(p.vel_surface, 1);
    document.getElementById("g-vel-vert").textContent = fmt(p.vel_vert, 1);
    document.getElementById("g-apo").textContent = fmtBig(p.apo);
    document.getElementById("g-peri").textContent = fmtBig(p.peri);
    document.getElementById("g-dv-total").textContent = fmtBig(p.dv_total);
    document.getElementById("g-dv-stage").textContent = fmtBig(p.dv_stage);
    document.getElementById("g-dv-vac").textContent = fmtBig(p.dv_total_vac);

    // Secondary gauges
    document.getElementById("g-fuel").textContent = fmt(p.fuel, 1);
    document.getElementById("g-fuel-max").textContent = fmt(p.fuel_max, 1);
    document.getElementById("g-oxidizer").textContent = fmt(p.oxidizer, 1);
    document.getElementById("g-oxidizer-max").textContent = fmt(p.oxidizer_max, 1);
    document.getElementById("g-mass").textContent = fmt(p.mass, 2);
    document.getElementById("g-thrust").textContent = fmt(p.thrust, 1);
    document.getElementById("g-q").textContent = fmt(p.q, 4);
    document.getElementById("g-force").textContent = fmt(p.g_force, 2);

    // Fuel bars
    updateBar("bar-fuel", p.fuel, p.fuel_max);
    updateBar("bar-oxidizer", p.oxidizer, p.oxidizer_max);

    // Orbit info
    document.getElementById("o-incl").textContent = fmt(p.incl, 2);
    document.getElementById("o-ecc").textContent = fmt(p.ecc, 4);

    // Position
    document.getElementById("t-lat").textContent = fmt(p.lat, 4) + "°";
    document.getElementById("t-lon").textContent = fmt(p.lon, 4) + "°";
}

function updateBar(id, value, max) {
    const el = document.getElementById(id);
    if (!el || value === null || max === null || max === 0) {
        if (el) el.style.width = "0%";
        return;
    }
    const pct = Math.max(0, Math.min(100, (value / max) * 100));
    el.style.width = pct + "%";
    el.className = "bar-fill" + (pct < 10 ? " critical" : pct < 25 ? " warning" : "");
}

// ---- Canvas plotting ----

function setupCanvas(canvas) {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    canvas.width = rect.width * dpr;
    canvas.height = rect.height * dpr;
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    return { ctx, width: rect.width, height: rect.height };
}

function drawAltitudePlot() {
    const canvas = document.getElementById("plot-altitude");
    const { ctx, width, height } = setupCanvas(canvas);
    ctx.clearRect(0, 0, width, height);

    const pad = { top: 20, right: 20, bottom: 30, left: 60 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    // Filter samples with valid altitude
    const samples = history.filter(s => s.payload && s.payload.alt_asl !== null && s.payload.alt_asl !== undefined);
    if (samples.length < 2) {
        drawNoData(ctx, width, height);
        return;
    }

    // Find ranges
    const times = samples.map(s => s.payload.met || 0);
    const alts = samples.map(s => s.payload.alt_asl);
    const tMin = Math.min(...times);
    const tMax = Math.max(...times);
    const aMin = Math.min(...alts, 0);
    const aMax = Math.max(...alts, 1000);
    const tRange = tMax - tMin || 1;
    const aRange = aMax - aMin || 1;

    // Draw axes
    ctx.strokeStyle = "#30363d";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(pad.left, pad.top);
    ctx.lineTo(pad.left, height - pad.bottom);
    ctx.lineTo(width - pad.right, height - pad.bottom);
    ctx.stroke();

    // Draw altitude line
    ctx.strokeStyle = "#58a6ff";
    ctx.lineWidth = 2;
    ctx.beginPath();
    samples.forEach((s, i) => {
        const x = pad.left + ((s.payload.met - tMin) / tRange) * plotW;
        const y = height - pad.bottom - ((s.payload.alt_asl - aMin) / aRange) * plotH;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // Draw apoapsis line if available
    const latest = samples[samples.length - 1].payload;
    if (latest.apo && latest.apo > 0) {
        const yApo = height - pad.bottom - ((latest.apo - aMin) / aRange) * plotH;
        if (yApo > pad.top && yApo < height - pad.bottom) {
            ctx.strokeStyle = "#3fb950";
            ctx.setLineDash([4, 4]);
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(pad.left, yApo);
            ctx.lineTo(width - pad.right, yApo);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillStyle = "#3fb950";
            ctx.font = "10px sans-serif";
            ctx.fillText("Ap " + fmtBig(latest.apo) + "m", width - pad.right - 60, yApo - 4);
        }
    }

    // Labels
    ctx.fillStyle = "#8b949e";
    ctx.font = "10px sans-serif";
    ctx.fillText(fmtBig(aMax) + "m", 5, pad.top + 4);
    ctx.fillText(fmtBig(aMin) + "m", 5, height - pad.bottom);
    ctx.fillText(fmtTime(tMin), pad.left, height - 8);
    ctx.fillText(fmtTime(tMax), width - pad.right - 40, height - 8);
}

function drawGroundTrack() {
    const canvas = document.getElementById("plot-ground");
    const { ctx, width, height } = setupCanvas(canvas);
    ctx.clearRect(0, 0, width, height);

    const pad = { top: 20, right: 20, bottom: 30, left: 40 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    const samples = history.filter(s =>
        s.payload && s.payload.lat !== null && s.payload.lon !== null &&
        s.payload.lat !== undefined && s.payload.lon !== undefined
    );
    if (samples.length < 2) {
        drawNoData(ctx, width, height);
        return;
    }

    // Find ranges (with some padding)
    const lats = samples.map(s => s.payload.lat);
    const lons = samples.map(s => s.payload.lon);
    let latMin = Math.min(...lats);
    let latMax = Math.max(...lats);
    let lonMin = Math.min(...lons);
    let lonMax = Math.max(...lons);

    // Ensure minimum range so single-point tracks are visible
    const minRange = 0.01;
    if (latMax - latMin < minRange) { latMin -= minRange; latMax += minRange; }
    if (lonMax - lonMin < minRange) { lonMin -= minRange; lonMax += minRange; }

    // Add 10% padding
    const latPad = (latMax - latMin) * 0.1;
    const lonPad = (lonMax - lonMin) * 0.1;
    latMin -= latPad; latMax += latPad;
    lonMin -= lonPad; lonMax += lonPad;

    const latRange = latMax - latMin;
    const lonRange = lonMax - lonMin;

    // Draw background grid
    ctx.strokeStyle = "#21262d";
    ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) {
        const x = pad.left + (i / 4) * plotW;
        const y = pad.top + (i / 4) * plotH;
        ctx.beginPath(); ctx.moveTo(x, pad.top); ctx.lineTo(x, height - pad.bottom); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(pad.left, y); ctx.lineTo(width - pad.right, y); ctx.stroke();
    }

    // Draw track
    ctx.strokeStyle = "#bc8cff";
    ctx.lineWidth = 2;
    ctx.beginPath();
    samples.forEach((s, i) => {
        const x = pad.left + ((s.payload.lon - lonMin) / lonRange) * plotW;
        const y = height - pad.bottom - ((s.payload.lat - latMin) / latRange) * plotH;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // Draw start (green) and current (red) markers
    const first = samples[0].payload;
    const last = samples[samples.length - 1].payload;

    const x0 = pad.left + ((first.lon - lonMin) / lonRange) * plotW;
    const y0 = height - pad.bottom - ((first.lat - latMin) / latRange) * plotH;
    ctx.fillStyle = "#3fb950";
    ctx.beginPath(); ctx.arc(x0, y0, 5, 0, Math.PI * 2); ctx.fill();

    const x1 = pad.left + ((last.lon - lonMin) / lonRange) * plotW;
    const y1 = height - pad.bottom - ((last.lat - latMin) / latRange) * plotH;
    ctx.fillStyle = "#f85149";
    ctx.beginPath(); ctx.arc(x1, y1, 5, 0, Math.PI * 2); ctx.fill();

    // Labels
    ctx.fillStyle = "#8b949e";
    ctx.font = "10px sans-serif";
    ctx.fillText(latMax.toFixed(3) + "°", 2, pad.top + 4);
    ctx.fillText(latMin.toFixed(3) + "°", 2, height - pad.bottom);
    ctx.fillText(lonMin.toFixed(3) + "°", pad.left, height - 8);
    ctx.fillText(lonMax.toFixed(3) + "°", width - pad.right - 40, height - 8);
}

function drawOrbitDiagram() {
    const canvas = document.getElementById("plot-orbit");
    const { ctx, width, height } = setupCanvas(canvas);
    ctx.clearRect(0, 0, width, height);

    if (history.length === 0) {
        drawNoData(ctx, width, height);
        return;
    }

    const latest = history[history.length - 1].payload;
    if (!latest || latest.apo === null || latest.apo === undefined || latest.apo < 0) {
        drawNoData(ctx, width, height, "Sub-orbital or landed");
        return;
    }

    const cx = width / 2;
    const cy = height / 2;

    // Kerbin radius = 600,000 m. Scale orbit to fit.
    const kerbinRadius = 600000;
    const apo = latest.apo;
    const peri = latest.peri;

    // Calculate scale: fit apoapsis + some margin
    const maxDist = kerbinRadius + Math.max(apo, peri, 0);
    const scale = (Math.min(width, height) * 0.42) / maxDist;

    const rKerbin = kerbinRadius * scale;
    const rApo = (kerbinRadius + apo) * scale;
    const rPeri = (kerbinRadius + peri) * scale;

    // Draw Kerbin
    ctx.fillStyle = "#1f6feb";
    ctx.beginPath();
    ctx.arc(cx, cy, rKerbin, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#58a6ff";
    ctx.lineWidth = 1;
    ctx.stroke();

    // Draw orbit ellipse
    // Semi-major axis and semi-minor axis in pixels
    const sma = (rApo + rPeri) / 2;
    const ecc = latest.ecc || 0;
    const smaRatio = Math.sqrt(Math.max(0, 1 - ecc * ecc));
    const smbPix = sma * smaRatio;

    // Center of ellipse is offset from focus (Kerbin center)
    const centerOffset = sma * ecc;

    ctx.strokeStyle = "#3fb950";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.ellipse(cx + centerOffset, cy, sma, smbPix, 0, 0, Math.PI * 2);
    ctx.stroke();

    // Draw apoapsis and periapsis markers
    ctx.fillStyle = "#3fb950";
    ctx.beginPath(); ctx.arc(cx + centerOffset + sma, cy, 4, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#d29922";
    ctx.beginPath(); ctx.arc(cx + centerOffset - sma, cy, 4, 0, Math.PI * 2); ctx.fill();

    // Draw current position (approximate — using true anomaly if available)
    // For simplicity, place it on the ellipse at a reasonable position
    ctx.fillStyle = "#f85149";
    ctx.beginPath(); ctx.arc(cx + centerOffset, cy - smbPix, 5, 0, Math.PI * 2); ctx.fill();

    // Labels
    ctx.fillStyle = "#8b949e";
    ctx.font = "11px sans-serif";
    ctx.fillText("Ap: " + fmtBig(apo) + "m", cx + centerOffset + sma + 8, cy + 4);
    ctx.fillText("Pe: " + fmtBig(peri) + "m", cx + centerOffset - sma - 50, cy + 4);
    ctx.fillText("Kerbin", cx - 20, cy + rKerbin + 16);
}

function drawNoData(ctx, width, height, message = "Waiting for telemetry...") {
    ctx.fillStyle = "#8b949e";
    ctx.font = "14px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(message, width / 2, height / 2);
    ctx.textAlign = "left";
}

function redrawAllPlots() {
    drawAltitudePlot();
    drawGroundTrack();
    drawOrbitDiagram();
}

// Redraw plots periodically and on resize
setInterval(redrawAllPlots, 2000);
window.addEventListener("resize", redrawAllPlots);
