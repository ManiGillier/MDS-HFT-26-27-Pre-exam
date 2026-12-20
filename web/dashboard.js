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

    // Attitude readouts + navball (redrawn on every sample)
    const hasAtt = p.pitch !== null && p.pitch !== undefined;
    document.getElementById("a-heading").textContent = hasAtt ? fmt(p.heading, 1) + "°" : "---";
    document.getElementById("a-cardinal").textContent = hasAtt ? cardinal(p.heading || 0) : "---";
    document.getElementById("a-pitch").textContent = hasAtt ? fmt(p.pitch, 1) + "°" : "---";
    document.getElementById("a-roll").textContent = hasAtt ? fmt(p.roll, 1) + "°" : "---";
    drawNavball(p);
    drawAscent();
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

// ---- Navball / artificial horizon ----

function cardinal(heading) {
    const dirs = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
                  "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
    return dirs[Math.round(((heading % 360) + 360) % 360 / 22.5) % 16];
}

function drawNavball(p) {
    const canvas = document.getElementById("navball");
    if (!canvas) return;
    if (!p) {
        p = history.length > 0 ? history[history.length - 1].payload : null;
    }
    const { ctx, width, height } = setupCanvas(canvas);
    ctx.clearRect(0, 0, width, height);

    const cx = width / 2;
    const cy = height / 2;
    const radius = Math.min(width, height) / 2 - 40;
    const ringR = radius + 20;
    const ppd = radius / 50;  // pixels per degree: 50 deg pitch puts horizon at ball edge

    const hasData = p && p.pitch !== null && p.pitch !== undefined;
    const pitch = hasData ? p.pitch : 0;
    const heading = hasData ? (p.heading || 0) : 0;
    const roll = hasData ? (p.roll || 0) : 0;

    // --- Ball interior: sky, ground, horizon, pitch ladder ---
    // Clipped to the ball circle. Transform order: center -> rotate(-roll)
    // -> shift down by pitch. Horizon drawn at local y=0 ends up tilted by
    // -roll with perpendicular distance pitch*ppd from center.
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, radius, 0, Math.PI * 2);
    ctx.clip();

    ctx.translate(cx, cy);
    ctx.rotate(-roll * Math.PI / 180);
    ctx.translate(0, pitch * ppd);

    const big = radius * 4;
    ctx.fillStyle = "#1f6feb";  // sky
    ctx.fillRect(-big, -big * 2, big * 2, big * 2);
    ctx.fillStyle = "#7a4a21";  // ground
    ctx.fillRect(-big, 0, big * 2, big * 2);

    // Horizon line
    ctx.strokeStyle = "#e6edf3";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(-big, 0);
    ctx.lineTo(big, 0);
    ctx.stroke();

    // Pitch ladder (solid above horizon, dashed below)
    ctx.lineWidth = 1;
    ctx.font = "9px sans-serif";
    ctx.textAlign = "center";
    for (let a = -80; a <= 80; a += 10) {
        if (a === 0) continue;
        const y = -a * ppd;
        const halfW = a % 20 === 0 ? 42 : 24;
        ctx.strokeStyle = "#e6edf3";
        if (a < 0) ctx.setLineDash([5, 4]); else ctx.setLineDash([]);
        ctx.beginPath();
        ctx.moveTo(-halfW, y);
        ctx.lineTo(-8, y);
        ctx.moveTo(8, y);
        ctx.lineTo(halfW, y);
        ctx.stroke();
        ctx.setLineDash([]);
        if (a % 20 === 0) {
            ctx.fillStyle = "#e6edf3";
            ctx.fillText(Math.abs(a).toString(), -halfW - 12, y + 3);
            ctx.fillText(Math.abs(a).toString(), halfW + 12, y + 3);
        }
    }
    ctx.restore();

    // Ball outline
    ctx.strokeStyle = "#30363d";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(cx, cy, radius, 0, Math.PI * 2);
    ctx.stroke();

    // --- Compass ring (rotates so current heading is at top) ---
    ctx.save();
    ctx.translate(cx, cy);
    const cardinals = { 0: "N", 90: "E", 180: "S", 270: "W" };
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let b = 0; b < 360; b += 15) {
        const ang = (b - heading - 90) * Math.PI / 180;
        const cos = Math.cos(ang);
        const sin = Math.sin(ang);
        if (cardinals[b] !== undefined) {
            ctx.font = "bold 12px sans-serif";
            ctx.fillStyle = b === 0 ? "#f85149" : "#e6edf3";
            ctx.fillText(cardinals[b], cos * ringR, sin * ringR);
        } else if (b % 45 === 0) {
            ctx.fillStyle = "#8b949e";
            ctx.beginPath();
            ctx.arc(cos * ringR, sin * ringR, 1.5, 0, Math.PI * 2);
            ctx.fill();
        } else {
            ctx.strokeStyle = "#8b949e";
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(cos * (ringR - 3), sin * (ringR - 3));
            ctx.lineTo(cos * (ringR + 3), sin * (ringR + 3));
            ctx.stroke();
        }
    }
    ctx.restore();

    // Heading bug (yellow triangle at top of ring)
    ctx.fillStyle = "#d29922";
    ctx.beginPath();
    ctx.moveTo(cx, cy - ringR + 6);
    ctx.lineTo(cx - 5, cy - ringR - 5);
    ctx.lineTo(cx + 5, cy - ringR - 5);
    ctx.closePath();
    ctx.fill();

    // --- Fixed aircraft symbol ---
    ctx.strokeStyle = "#f0883e";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(cx - 42, cy);
    ctx.lineTo(cx - 14, cy);
    ctx.lineTo(cx - 14, cy + 7);
    ctx.moveTo(cx + 42, cy);
    ctx.lineTo(cx + 14, cy);
    ctx.lineTo(cx + 14, cy + 7);
    ctx.stroke();
    ctx.fillStyle = "#f0883e";
    ctx.beginPath();
    ctx.arc(cx, cy, 3.5, 0, Math.PI * 2);
    ctx.fill();

    if (!hasData) {
        drawNoData(ctx, width, height, "No attitude data");
    }
}

// ---- Ascent profile: altitude vs time + ballistic prediction ----

const KERBIN_RADIUS = 600000;
const KERBIN_G0 = 9.81;

function gravityAt(altM) {
    const r = KERBIN_RADIUS + Math.max(altM, 0);
    return KERBIN_G0 * (KERBIN_RADIUS / r) * (KERBIN_RADIUS / r);
}

function fmtAlt(m) {
    if (m === null || m === undefined || isNaN(m)) return "---";
    if (Math.abs(m) >= 1000) return (m / 1000).toFixed(1) + " km";
    return m.toFixed(0) + " m";
}

function fmtMET(s) {
    if (s === null || s === undefined || isNaN(s)) return "---";
    s = Math.max(0, Math.round(s));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    if (h > 0) return `${h}h${String(m).padStart(2, "0")}m`;
    if (m > 0) return `${m}m${String(sec).padStart(2, "0")}s`;
    return `${sec}s`;
}

function drawAscent() {
    const canvas = document.getElementById("ascent");
    if (!canvas) return;
    const { ctx, width, height } = setupCanvas(canvas);
    ctx.clearRect(0, 0, width, height);

    const pad = { top: 26, right: 14, bottom: 26, left: 52 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    const samples = history.filter(s => s.payload &&
        s.payload.alt_asl !== null && s.payload.alt_asl !== undefined &&
        s.payload.met !== null && s.payload.met !== undefined);
    if (samples.length < 2) {
        drawNoData(ctx, width, height, "Waiting for telemetry...");
        return;
    }

    const latest = samples[samples.length - 1].payload;
    const nowMet = latest.met;
    const curAlt = Math.max(latest.alt_asl, 0);
    const velVert = latest.vel_vert || 0;
    const status = latest.status || "";
    const apo = (latest.apo !== null && latest.apo !== undefined && latest.apo > 0) ? latest.apo : null;
    const peri = (latest.peri !== null && latest.peri !== undefined && latest.peri > 0) ? latest.peri : null;

    // --- ballistic prediction (engines off), numeric integration with
    // altitude-varying gravity. Not drawn in orbit (centrifugal support
    // is not modeled) or when landed/prelaunch/splashed. ---
    const canPredict = status !== "ORBITING" && status !== "PRELAUNCH" &&
                       status !== "LANDED" && status !== "SPLASHED";
    const pred = [];
    let impactT = null;
    let predApex = curAlt;
    if (canPredict) {
        let h = curAlt, v = velVert, t = nowMet;
        const dt = 1.0;
        for (let i = 0; i < 600; i++) {
            v -= gravityAt(h) * dt;
            h += v * dt;
            t += dt;
            if (h > predApex) predApex = h;
            if (h <= 0) { pred.push({ t, h: 0 }); impactT = t; break; }
            pred.push({ t, h });
            if (v < 0 && h < curAlt * 0.5 && pred.length > 30) break;
            if (t - nowMet > 240) break;
        }
    }
    const predEnd = pred.length ? pred[pred.length - 1].t : nowMet;

    // --- ranges ---
    let tMin = samples[0].payload.met;
    let tMax = Math.max(predEnd, nowMet + 10);
    if (tMax - tMin < 30) tMin = tMax - 30;
    const hMax = Math.max(apo ? apo * 1.12 : 0, curAlt * 1.25, predApex * 1.08, 200);

    const X = (t) => pad.left + ((t - tMin) / (tMax - tMin)) * plotW;
    const Y = (h) => pad.top + plotH - (h / hMax) * plotH;

    // --- grid + altitude labels ---
    ctx.strokeStyle = "#21262d";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#8b949e";
    ctx.font = "9px sans-serif";
    ctx.textAlign = "right";
    for (let i = 0; i <= 4; i++) {
        const h = hMax * (i / 4);
        const y = Y(h);
        ctx.beginPath(); ctx.moveTo(pad.left, y); ctx.lineTo(width - pad.right, y); ctx.stroke();
        ctx.fillText(fmtAlt(h), pad.left - 6, y + 3);
    }
    ctx.textAlign = "left";

    // ground line
    ctx.strokeStyle = "#30363d";
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(pad.left, Y(0)); ctx.lineTo(width - pad.right, Y(0)); ctx.stroke();

    // --- apoapsis / periapsis lines (KSP's own prediction) ---
    if (apo !== null && apo <= hMax) {
        const y = Y(apo);
        ctx.strokeStyle = "#3fb950";
        ctx.setLineDash([5, 4]);
        ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.moveTo(pad.left, y); ctx.lineTo(width - pad.right, y); ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = "#3fb950";
        ctx.textAlign = "right";
        ctx.fillText("Ap " + fmtAlt(apo), width - pad.right - 4, y - 4);
        ctx.textAlign = "left";
    }
    if (peri !== null && peri <= hMax) {
        const y = Y(peri);
        ctx.strokeStyle = "#d29922";
        ctx.setLineDash([2, 4]);
        ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(pad.left, y); ctx.lineTo(width - pad.right, y); ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = "#d29922";
        ctx.textAlign = "right";
        ctx.fillText("Pe " + fmtAlt(peri), width - pad.right - 4, y + 10);
        ctx.textAlign = "left";
    }

    // --- "now" separator ---
    const xNow = X(nowMet);
    ctx.strokeStyle = "#30363d";
    ctx.setLineDash([2, 3]);
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(xNow, pad.top); ctx.lineTo(xNow, pad.top + plotH); ctx.stroke();
    ctx.setLineDash([]);

    // --- flown trace ---
    ctx.strokeStyle = "#58a6ff";
    ctx.lineWidth = 2;
    ctx.beginPath();
    samples.forEach((s, i) => {
        const x = X(s.payload.met);
        const y = Y(Math.max(s.payload.alt_asl, 0));
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // --- predicted trajectory (engines off) ---
    if (pred.length > 1) {
        ctx.strokeStyle = "#d29922";
        ctx.setLineDash([5, 4]);
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(xNow, Y(curAlt));
        pred.forEach(p => ctx.lineTo(X(p.t), Y(p.h)));
        ctx.stroke();
        ctx.setLineDash([]);

        if (impactT !== null) {
            const xi = X(impactT), yi = Y(0);
            ctx.strokeStyle = "#f85149";
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.moveTo(xi - 4, yi - 4); ctx.lineTo(xi + 4, yi + 4);
            ctx.moveTo(xi - 4, yi + 4); ctx.lineTo(xi + 4, yi - 4);
            ctx.stroke();
            ctx.fillStyle = "#f85149";
            ctx.font = "9px sans-serif";
            ctx.textAlign = "center";
            ctx.fillText("impact in " + fmtMET(impactT - nowMet), xi, yi - 8);
            ctx.textAlign = "left";
        }
    }

    // --- current altitude marker ---
    const xCur = X(nowMet), yCur = Y(curAlt);
    ctx.fillStyle = "#f0883e";
    ctx.beginPath(); ctx.arc(xCur, yCur, 4, 0, Math.PI * 2); ctx.fill();
    ctx.font = "bold 11px sans-serif";
    const rightSide = xCur > width * 0.7;
    ctx.textAlign = rightSide ? "right" : "left";
    ctx.fillText(fmtAlt(curAlt), rightSide ? xCur - 8 : xCur + 8, yCur - 8);
    ctx.textAlign = "left";

    // --- time labels ---
    ctx.fillStyle = "#8b949e";
    ctx.font = "9px sans-serif";
    ctx.fillText("T+" + fmtMET(tMin), pad.left, height - 8);
    ctx.textAlign = "center";
    ctx.fillText("now", xNow, height - 8);
    ctx.textAlign = "right";
    ctx.fillText("T+" + fmtMET(tMax), width - pad.right, height - 8);
    ctx.textAlign = "left";
}

function redrawAllPlots() {
    drawAltitudePlot();
    drawGroundTrack();
    drawOrbitDiagram();
    drawNavball();
    drawAscent();
}

// Redraw plots periodically and on resize
setInterval(redrawAllPlots, 2000);
window.addEventListener("resize", redrawAllPlots);
