/* KMC Dashboard — canvas plotting and gauge updates */

"use strict";

// ---- Data buffer ----
const MAX_HISTORY = 3000;  // keep last ~10 minutes at 5 Hz (executor v0.9.0 rate; was 600 at 1 Hz)
const history = [];

// Shared command-dial state (set by the dials in app.js, read by the
// navball heading bug). dashboard.js loads before app.js.
var cmdDial = { heading: 90, pitch: 45, roll: 0 };

// Navball frame mode (KSP-style): ORBIT or SURFACE. Affects the
// prograde/retrograde markers and the velocity tape. Persisted.
function loadNavMode() {
    try { return localStorage.getItem("kmc_nav_mode") || "ORBIT"; } catch (e) { return "ORBIT"; }
}
var navMode = loadNavMode();

function pushSample(sample) {
    // Drop exact duplicates (same boot + universal time): the WS server
    // re-sends the latest sample on every connect, and a reconnect must
    // not append a second copy of the tail sample.
    const p = sample && sample.payload;
    const last = history.length ? history[history.length - 1].payload : null;
    if (p && last && p.boot === last.boot && p.ut === last.ut) return;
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

// Stage-needed alert thresholds (m/s). Telemetry dv values are integers
// (kOS, rounded): a current stage at or below DV_STAGE_EMPTY is
// considered spent; the rocket still has delta-v when dv_total is
// above DV_ROCKET_MIN.
const DV_STAGE_EMPTY = 5;
const DV_ROCKET_MIN = 5;

// Blink the STAGE button red/white when the current stage is spent
// but the rocket still has delta-v left ("stage now" indicator).
function updateStageAlert(p) {
    const btn = document.getElementById("btn-stage");
    if (!btn) return;
    const dvStage = p.dv_stage, dvTotal = p.dv_total;
    const stageSpent = dvStage !== null && dvStage !== undefined && dvStage <= DV_STAGE_EMPTY;
    const rocketHasDv = dvTotal !== null && dvTotal !== undefined && dvTotal > DV_ROCKET_MIN;
    btn.classList.toggle("stage-empty", stageSpent && rocketHasDv);
}

function updateGauges(p) {
    // Status bar
    document.getElementById("t-met").textContent = fmtTime(p.met);
    document.getElementById("t-status").textContent = p.status || "---";
    document.getElementById("t-stage").textContent = p.stage ?? "-";

    // FMA annunciators
    if (p.throttle !== null && p.throttle !== undefined) {
        document.getElementById("t-throttle").textContent = Math.round(p.throttle * 100) + "%";
    }

    // Systems column (altitude/velocity now live on the PFD tapes)
    document.getElementById("g-apo").textContent = fmtBig(p.apo);
    document.getElementById("g-peri").textContent = fmtBig(p.peri);
    document.getElementById("g-dv-total").textContent = fmtBig(p.dv_total);
    document.getElementById("g-dv-stage").textContent = fmtBig(p.dv_stage);
    document.getElementById("g-dv-vac").textContent = fmtBig(p.dv_total_vac);
    updateStageAlert(p);

    // Secondary gauges
    document.getElementById("g-fuel").textContent = fmt(p.fuel, 1);
    document.getElementById("g-fuel-max").textContent = fmt(p.fuel_max, 1);
    document.getElementById("g-oxidizer").textContent = fmt(p.oxidizer, 1);
    document.getElementById("g-oxidizer-max").textContent = fmt(p.oxidizer_max, 1);
    document.getElementById("g-mass").textContent = fmt(p.mass, 2);
    document.getElementById("g-thrust").textContent = fmt(p.thrust, 1);
    document.getElementById("g-q").textContent = fmt(p.q, 4);
    document.getElementById("g-force").textContent = fmt(p.g_force, 2);

    // Session maxima (Max-Q / peak G) — computed from history, so they
    // reset together with the telemetry history on executor reboot.
    let maxQ = null, maxG = null;
    for (const s of history) {
        const pl = s.payload;
        if (!pl) continue;
        if (pl.q !== null && pl.q !== undefined && (maxQ === null || pl.q > maxQ)) maxQ = pl.q;
        if (pl.g_force !== null && pl.g_force !== undefined && (maxG === null || pl.g_force > maxG)) maxG = pl.g_force;
    }
    document.getElementById("g-q-max").textContent = maxQ !== null ? "max " + fmt(maxQ, 4) : "";
    document.getElementById("g-force-max").textContent = maxG !== null ? "max " + fmt(maxG, 2) : "";

    // Fuel bars
    updateBar("bar-fuel", p.fuel, p.fuel_max);
    updateBar("bar-oxidizer", p.oxidizer, p.oxidizer_max);

    // Orbit info
    document.getElementById("o-incl").textContent = fmt(p.incl, 2);
    document.getElementById("o-ecc").textContent = fmt(p.ecc, 4);

    // Position
    document.getElementById("t-lat").textContent = fmt(p.lat, 4) + "°";
    document.getElementById("t-lon").textContent = fmt(p.lon, 4) + "°";

    // On-glass instruments (PFD): navball, tapes, heading ribbon, context panel
    drawNavball(p);
    drawTapes(p);
    drawHdgRibbon(p);
    updateContextPanel();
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

function drawOrbitDiagram(canvasId) {
    const canvas = document.getElementById(canvasId || "orbitpanel");
    if (!canvas) return;
    const { ctx, width, height } = setupCanvas(canvas);
    ctx.clearRect(0, 0, width, height);

    if (history.length === 0) {
        drawNoData(ctx, width, height);
        return;
    }

    const latest = history[history.length - 1].payload;
    if (!latest || latest.apo === null || latest.apo === undefined || latest.apo < 0) {
        drawNoData(ctx, width, height, "No orbit (landed)");
        return;
    }

    const cx = width / 2;
    const cy = height / 2;

    // All distances below are from Kerbin's CENTER, derived from
    // apo/peri alone (NO clamping) so the ellipse, markers and vessel
    // position are always mutually consistent — including sub-orbital
    // arcs whose periapsis lies inside the planet (KSP's map view draws
    // those crossing Kerbin; we occlude the sub-surface part by drawing
    // Kerbin on top of the ellipse). The old code clamped peri to 0
    // while using the true eccentricity, which produced a badly
    // mis-scaled ellipse (apo marker ~40% too far out, vessel off the
    // ellipse) — the "wrong scale" bug.
    const R = KERBIN_RADIUS;
    const rA = R + latest.apo;   // center distance at apoapsis
    const rP = R + latest.peri;  // center distance at periapsis (may be < R)
    if (rA <= 0 || rP <= 0) {
        drawNoData(ctx, width, height, "Impact trajectory");
        return;
    }
    const smaM = (rA + rP) / 2;          // true semi-major axis (meters)
    const ecc = (rA - rP) / (rA + rP);   // derived — consistent by construction
    if (ecc >= 1) {
        drawNoData(ctx, width, height, "Impact trajectory");
        return;
    }

    // Scale: fit the apoapsis distance (farthest point from Kerbin's
    // center). Kerbin always fits too, since R <= rA when apo >= 0.
    const scale = (Math.min(width, height) * 0.42) / rA;
    const rKerbin = R * scale;
    const sma = smaM * scale;                       // semi-major, pixels
    const smb = sma * Math.sqrt(Math.max(0, 1 - ecc * ecc));
    const centerOffset = sma * ecc;                 // focus offset from ellipse center

    // --- orbit ellipse first, Kerbin drawn on top (occludes the
    // sub-surface part of sub-orbital arcs, KSP map-view style) ---
    ctx.strokeStyle = "#3fb950";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.ellipse(cx + centerOffset, cy, sma, smb, 0, 0, Math.PI * 2);
    ctx.stroke();

    // --- Kerbin ---
    ctx.fillStyle = "#1f6feb";
    ctx.beginPath();
    ctx.arc(cx, cy, rKerbin, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#58a6ff";
    ctx.lineWidth = 1;
    ctx.stroke();

    // --- apoapsis marker at the true rA (right of Kerbin) ---
    ctx.fillStyle = "#3fb950";
    ctx.beginPath(); ctx.arc(cx + rA * scale, cy, 4, 0, Math.PI * 2); ctx.fill();

    // --- periapsis marker only when above the surface ---
    const periAbove = latest.peri > 0;
    if (periAbove) {
        ctx.fillStyle = "#d29922";
        ctx.beginPath(); ctx.arc(cx - rP * scale, cy, 4, 0, Math.PI * 2); ctx.fill();
    }

    // --- vessel position from true anomaly (executor `ta` field) ---
    // r(ta) = a(1-e^2)/(1+e*cos ta), ta measured from periapsis. Peri is
    // at -x (left) of the focus, apo at +x (right): screen angle
    // phi = PI - ta. Drawn only when above the surface.
    const ta = latest.ta;
    if (ta !== null && ta !== undefined && ta >= 0) {
        const taRad = ta * Math.PI / 180;
        const rM = smaM * (1 - ecc * ecc) / (1 + ecc * Math.cos(taRad));
        if (rM > R) {
            const rPx = rM * scale;
            const phi = Math.PI - taRad;
            const vx = cx + rPx * Math.cos(phi);
            const vy = cy - rPx * Math.sin(phi);
            ctx.fillStyle = "#f85149";
            ctx.beginPath(); ctx.arc(vx, vy, 5, 0, Math.PI * 2); ctx.fill();
            ctx.strokeStyle = "#f85149";
            ctx.lineWidth = 1;
            ctx.beginPath(); ctx.arc(vx, vy, 9, 0, Math.PI * 2); ctx.stroke();
        }
    }

    // --- labels (corner-anchored so they never overflow the small panel) ---
    ctx.fillStyle = "#8b949e";
    ctx.font = "11px sans-serif";
    ctx.textAlign = "right";
    ctx.fillText("Ap " + fmtBig(latest.apo) + "m", width - 4, 14);
    ctx.textAlign = "left";
    if (periAbove) {
        ctx.fillText("Pe " + fmtBig(latest.peri) + "m", 4, 14);
    } else {
        ctx.fillText("Pe below surface", 4, 14);
    }
    ctx.fillText("Kerbin", cx - 20, Math.min(cy + rKerbin + 16, height - 4));
}

// ---- Contextual panel: ascent profile < 100 km, orbital profile >= 100 km ----

const PANEL_ORBIT_ALT = 100000;  // meters ASL
// null = not yet applied: the first updateContextPanel() always sets the
// mode classes, so the JS never relies on the HTML initial class state.
let panelMode = null;

function updateContextPanel() {
    const latest = history.length ? history[history.length - 1].payload : null;
    const alt = (latest && latest.alt_asl !== null && latest.alt_asl !== undefined)
        ? latest.alt_asl : 0;
    const mode = alt >= PANEL_ORBIT_ALT ? "orbit" : "ascent";

    if (mode !== panelMode) {
        panelMode = mode;
        // Swap sizes + order via CSS classes (active profile big on top).
        // setupCanvas reads getBoundingClientRect on every draw, so the
        // draws below pick up the new canvas sizes immediately.
        const profiles = document.getElementById("profiles");
        if (profiles) {
            profiles.classList.toggle("mode-orbit", mode === "orbit");
            profiles.classList.toggle("mode-ascent", mode === "ascent");
        }
    }

    // Both profiles are always visible — draw both on every update.
    drawAscent();
    drawOrbitDiagram("orbitpanel");
}

function redrawAllPlots() {
    drawAltitudePlot();
    drawGroundTrack();
    drawNavball();
    drawTapes();
    drawHdgRibbon();
    updateContextPanel();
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

// Draw a direction marker on the navball from ship-frame components
// (x=right, y=up, z=forward/nose — executor prog_x/prog_y/prog_z).
// Orthographic sphere projection: front hemisphere (z>0) maps inside
// the ball; behind (z<0) clamps to the rim at reduced opacity.
function drawDirMarker(ctx, cx, cy, R, x, y, z, color, label) {
    if (x === null || x === undefined || isNaN(x)) return;
    let sx = x, sy = y, behind = false;
    const r2 = x * x + y * y;
    if (z < 0) {
        const m = Math.sqrt(r2);
        if (m < 1e-6) return;  // directly behind — no defined rim direction
        sx = x / m; sy = y / m;
        behind = true;
    } else if (r2 > 1) {
        const m = Math.sqrt(r2);
        sx = x / m; sy = y / m;
    }
    const px = cx + sx * R;
    const py = cy - sy * R;
    ctx.globalAlpha = behind ? 0.45 : 1.0;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(px, py, 7, 0, Math.PI * 2);
    ctx.stroke();
    ctx.font = "bold 9px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(label, px, py + 0.5);
    ctx.globalAlpha = 1.0;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
}

// ---- PFD tapes + heading ribbon (airliner style) ----

// Pick a "nice" tick step (1/2/5 × 10^n) for a given span.
function niceStep(span, targetTicks) {
    const raw = span / Math.max(1, targetTicks);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    let mult;
    if (norm < 1.5) mult = 1;
    else if (norm < 3.5) mult = 2;
    else if (norm < 7.5) mult = 5;
    else mult = 10;
    return mult * mag;
}

// Smallest signed difference a-b in degrees, wrapped to [-180, 180].
function angleDiff(a, b) {
    return ((a - b) % 360 + 540) % 360 - 180;
}

// Generic vertical tape: scrolling ticks, current value in a center box
// with a pointer to the tape. Optional VSI strip on the right edge.
function drawVerticalTape(canvasId, value, cfg) {
    const canvas = document.getElementById(canvasId);
    if (!canvas) return;
    const { ctx, width, height } = setupCanvas(canvas);
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = "#0d1117";
    ctx.fillRect(0, 0, width, height);

    const hasVsi = cfg.vsi !== null && cfg.vsi !== undefined;
    const vsiW = hasVsi ? 26 : 0;
    const tapeW = width - vsiW;
    const hasData = value !== null && value !== undefined && !isNaN(value);
    const v = hasData ? value : 0;
    const span = cfg.span(v);
    const step = niceStep(span, 5);
    const cy = height / 2;
    const ppu = (height / 2 - 30) / span;

    // Title
    ctx.fillStyle = "#8b949e";
    ctx.font = "8px sans-serif";
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillText(cfg.title, 4, 3);

    // Tape edge line
    ctx.strokeStyle = "#30363d";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(tapeW - 6, 14);
    ctx.lineTo(tapeW - 6, height - 16);
    ctx.stroke();

    // Ticks + labels (every other tick labeled)
    ctx.font = "8.5px sans-serif";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    const start = Math.ceil((v - span) / step) * step;
    let i = 0;
    for (let t = start; t <= v + span; t += step, i++) {
        const y = cy - (t - v) * ppu;
        if (y < 16 || y > height - 18) continue;
        ctx.strokeStyle = "#8b949e";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(tapeW - 6, y);
        ctx.lineTo(tapeW - 12, y);
        ctx.stroke();
        if (i % 2 === 0) {
            ctx.fillStyle = "#8b949e";
            ctx.fillText(cfg.tickFormat(t), tapeW - 15, y);
        }
    }

    // Center value box + pointer (drawn over the tape, PFD style)
    const boxH = 24;
    ctx.fillStyle = "#161b22";
    ctx.strokeStyle = "#58a6ff";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.rect(2, cy - boxH / 2, tapeW - 16, boxH);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#58a6ff";
    ctx.beginPath();
    ctx.moveTo(tapeW - 14, cy);
    ctx.lineTo(tapeW - 6, cy - 5);
    ctx.lineTo(tapeW - 6, cy + 5);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = hasData ? "#e6edf3" : "#8b949e";
    ctx.font = "bold 14px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(hasData ? cfg.boxFormat(v) : "---", (tapeW - 14) / 2, cy + 1);

    // Sub line (bottom-left)
    if (cfg.sub) {
        ctx.fillStyle = "#8b949e";
        ctx.font = "8.5px sans-serif";
        ctx.textAlign = "left";
        ctx.textBaseline = "bottom";
        ctx.fillText(cfg.sub, 4, height - 3);
    }

    // VSI strip (vertical speed indicator, right edge)
    if (hasVsi) {
        const vx = width - vsiW / 2;
        ctx.fillStyle = "#161b22";
        ctx.fillRect(width - vsiW, 14, vsiW, height - 30);
        ctx.strokeStyle = "#30363d";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(vx, 18);
        ctx.lineTo(vx, height - 20);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(vx - 5, cy);
        ctx.lineTo(vx + 5, cy);
        ctx.stroke();
        const clamped = Math.max(-150, Math.min(150, cfg.vsi));
        const ny = cy - (clamped / 150) * (height / 2 - 34);
        ctx.strokeStyle = "#3fb950";
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.moveTo(vx, cy);
        ctx.lineTo(vx, ny);
        ctx.stroke();
        ctx.fillStyle = "#8b949e";
        ctx.font = "8px sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        ctx.fillText("VSI", vx, 16);
        ctx.textBaseline = "bottom";
        ctx.fillText((cfg.vsi > 0 ? "+" : "") + cfg.vsi.toFixed(0), vx, height - 16);
    }
}

// Both tapes, fed from one telemetry payload.
function drawTapes(p) {
    if (!p) p = history.length > 0 ? history[history.length - 1].payload : null;
    const hasAlt = p && p.alt_asl !== null && p.alt_asl !== undefined;

    // Velocity tape follows the navball frame mode (KSP-style): the
    // selected frame's speed in the center box, the other as sub-line.
    const hasOrb = p && p.vel_orbit !== null && p.vel_orbit !== undefined;
    const hasSurf = p && p.vel_surface !== null && p.vel_surface !== undefined;
    const useSurf = navMode === "SURFACE" && hasSurf;
    const mainVel = useSurf ? p.vel_surface : (hasOrb ? p.vel_orbit : null);
    const otherVel = useSurf ? (hasOrb ? p.vel_orbit : null) : (hasSurf ? p.vel_surface : null);
    drawVerticalTape("tape-vel", mainVel, {
        title: useSurf ? "VSUR m/s" : "VORB m/s",
        span: (v) => Math.max(40, Math.abs(v) * 0.25),
        boxFormat: (v) => v.toFixed(0),
        tickFormat: (t) => String(Math.round(t)),
        sub: otherVel !== null ? (useSurf ? "ORB " : "SFC ") + otherVel.toFixed(0) : "",
        vsi: null,
    });

    drawVerticalTape("tape-alt", hasAlt ? p.alt_asl : null, {
        title: "ALT m",
        span: (v) => Math.max(200, Math.abs(v) * 0.25),
        boxFormat: (v) => fmtBig(v),
        tickFormat: (t) => fmtBig(t),
        sub: hasAlt && p.alt_agl !== null && p.alt_agl !== undefined
            ? "AGL " + fmtBig(p.alt_agl) : "",
        vsi: (p && p.vel_vert !== null && p.vel_vert !== undefined) ? p.vel_vert : null,
    });
}

// Horizontal heading ribbon under the navball: scrolling compass tape,
// current heading in a center box, selected-heading bug (cyan).
function drawHdgRibbon(p) {
    const canvas = document.getElementById("ribbon-hdg");
    if (!canvas) return;
    if (!p) p = history.length > 0 ? history[history.length - 1].payload : null;
    const { ctx, width, height } = setupCanvas(canvas);
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = "#0d1117";
    ctx.fillRect(0, 0, width, height);

    const hasData = p && p.heading !== null && p.heading !== undefined;
    const hdg = hasData ? ((p.heading % 360) + 360) % 360 : 0;
    const cx = width / 2;
    const ppd = width / 140;  // visible window: ±70°
    const cardinals = { 0: "N", 90: "E", 180: "S", 270: "W" };

    // Tape baseline
    ctx.strokeStyle = "#30363d";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, height - 4);
    ctx.lineTo(width, height - 4);
    ctx.stroke();

    // Ticks every 5°, labels every 30° (cardinals lettered)
    for (let d = -70; d <= 70; d += 5) {
        const x = cx + d * ppd;
        if (x < 2 || x > width - 2) continue;
        const hh = (((hdg + d) % 360) + 360) % 360;
        const isCardinal = hh % 90 === 0;
        const isLabel = hh % 30 === 0;
        ctx.strokeStyle = isCardinal ? "#e6edf3" : "#8b949e";
        ctx.lineWidth = isCardinal ? 2 : 1;
        ctx.beginPath();
        ctx.moveTo(x, height - 4);
        ctx.lineTo(x, height - (isLabel ? 13 : 8));
        ctx.stroke();
        if (isLabel) {
            ctx.fillStyle = isCardinal ? "#e6edf3" : "#8b949e";
            ctx.font = (isCardinal ? "bold " : "") + "9px sans-serif";
            ctx.textAlign = "center";
            ctx.textBaseline = "top";
            const lbl = isCardinal ? cardinals[hh] : String(Math.round(hh) % 360).padStart(3, "0");
            ctx.fillText(lbl, x, 1);
        }
    }

    // Selected-heading bug (follows the HDG dial)
    const bugD = angleDiff(cmdDial.heading, hdg);
    if (Math.abs(bugD) <= 70) {
        const x = cx + bugD * ppd;
        ctx.fillStyle = "#58a6ff";
        ctx.beginPath();
        ctx.moveTo(x, height - 5);
        ctx.lineTo(x - 5, height - 13);
        ctx.lineTo(x + 5, height - 13);
        ctx.closePath();
        ctx.fill();
    }

    // Center value box + pointer
    const boxW = 58, boxH = 20;
    ctx.fillStyle = "#161b22";
    ctx.strokeStyle = "#e6edf3";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.rect(cx - boxW / 2, height - 4 - boxH - 8, boxW, boxH);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#e6edf3";
    ctx.beginPath();
    ctx.moveTo(cx, height - 4);
    ctx.lineTo(cx - 4, height - 12);
    ctx.lineTo(cx + 4, height - 12);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = hasData ? "#e6edf3" : "#8b949e";
    ctx.font = "bold 12px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    const hdgTxt = hasData ? String(Math.round(hdg) % 360).padStart(3, "0") + "°" : "---";
    ctx.fillText(hdgTxt, cx, height - 4 - boxH / 2 - 8);
}

// ---- Orthographic navball interior (KSP-style) ----
// Projects world directions through the executor-emitted frame vectors
// (axes = ship right/up/forward, ref = horizontal north/east/local up,
// all in world frame). Same projection convention as drawDirMarker, so
// markers and interior always agree. Used when the executor emits frame
// vectors; older executors fall back to the legacy linear interior.

function buildNavFrame(p) {
    if (!p || !p.axes || !p.ref) return null;
    if (!Array.isArray(p.axes) || !Array.isArray(p.ref)) return null;
    if (p.axes.length < 3 || p.ref.length < 3) return null;
    const mag = (v) => Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    for (const v of [...p.axes, ...p.ref]) {
        if (!Array.isArray(v) || v.length < 3 || mag(v) < 0.5) return null;
    }
    return { r: p.axes[0], u: p.axes[1], f: p.axes[2], n: p.ref[0], e: p.ref[1], up: p.ref[2] };
}

// World direction at compass heading / elevation, built from ref vectors.
function navDir(frame, headingDeg, elevDeg) {
    const h = headingDeg * Math.PI / 180, e = elevDeg * Math.PI / 180;
    const ch = Math.cos(h), sh = Math.sin(h), ce = Math.cos(e), se = Math.sin(e);
    const d = [0, 0, 0];
    for (let i = 0; i < 3; i++) {
        d[i] = (frame.n[i] * ch + frame.e[i] * sh) * ce + frame.up[i] * se;
    }
    return d;
}

// Orthographic projection of a world direction onto the ball.
// z > 0 = front hemisphere, z <= 0 = behind (same convention as
// drawDirMarker).
function navProject(frame, d, cx, cy, R) {
    const x = d[0] * frame.r[0] + d[1] * frame.r[1] + d[2] * frame.r[2];
    const y = d[0] * frame.u[0] + d[1] * frame.u[1] + d[2] * frame.u[2];
    const z = d[0] * frame.f[0] + d[1] * frame.f[1] + d[2] * frame.f[2];
    return { x: cx + x * R, y: cy - y * R, z: z };
}

// Elevation of a world direction above the local horizon.
function navElevation(frame, d) {
    const dot = d[0] * frame.up[0] + d[1] * frame.up[1] + d[2] * frame.up[2];
    return Math.asin(Math.max(-1, Math.min(1, dot)));
}

// Front-hemisphere arc of a constant-elevation circle, as contiguous
// screen points. Starts iterating at a heading where the circle passes
// behind the ball so the front arc comes out contiguous (no wrap gap).
function navElevArc(frame, cx, cy, R, elevDeg, stepDeg) {
    stepDeg = stepDeg || 4;
    let start = 0;
    for (let h = 0; h < 360; h += stepDeg) {
        const pr = navProject(frame, navDir(frame, h, elevDeg), cx, cy, R);
        if (pr.z <= 0) { start = h; break; }
    }
    const pts = [];
    const n = Math.round(360 / stepDeg);
    for (let i = 0; i < n; i++) {
        const h = (start + i * stepDeg) % 360;
        const pr = navProject(frame, navDir(frame, h, elevDeg), cx, cy, R);
        if (pr.z > 0) pts.push({ x: pr.x, y: pr.y });
    }
    return pts;
}

// Screen points of the rim arc from angle a1 to a0 passing through angle
// g (canvas atan2 angles). Sampled as a polyline to avoid arc-direction
// confusion. Used to close the ground fill along the ball rim.
function rimArcPoints(cx, cy, R, a1, a0, g) {
    const TAU = Math.PI * 2;
    const norm = (a) => ((a % TAU) + TAU) % TAU;
    a1 = norm(a1); a0 = norm(a0); g = norm(g);
    const cwDist = norm(a0 - a1);   // increasing-angle sweep from a1 to a0
    const cwG = norm(g - a1);        // where g lies within that sweep
    const goesCW = cwG <= cwDist;
    const sweep = goesCW ? cwDist : norm(a1 - a0);
    const pts = [];
    const steps = 32;
    for (let i = 0; i <= steps; i++) {
        const a = goesCW ? a1 + sweep * (i / steps) : a1 - sweep * (i / steps);
        pts.push([cx + R * Math.cos(a), cy + R * Math.sin(a)]);
    }
    return pts;
}

// KSP-style ball interior: curved horizon, curved pitch ladder,
// equator compass rose (ticks + numbers rotating with the ball).
function drawNavballInteriorOrtho(ctx, frame, cx, cy, R, p) {
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.clip();

    // --- sky: full disk ---
    ctx.fillStyle = "#1f6feb";
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.fill();

    // --- horizon arc (front hemisphere of the horizontal great circle) ---
    const horizon = navElevArc(frame, cx, cy, R, 0, 3);
    const noseElev = navElevation(frame, frame.f);

    // --- ground fill: horizon arc + rim arc through the ground side ---
    if (horizon.length >= 2) {
        // ground-side rim angle: rim point with the lowest elevation
        let gAngle = Math.PI / 2, gElev = Infinity;
        for (let deg = 0; deg < 360; deg += 5) {
            const th = deg * Math.PI / 180;
            const ct = Math.cos(th), st = Math.sin(th);
            // rim screen point -> ship comps (cos, -sin, 0) -> world dir
            const d = [0, 0, 0];
            for (let i = 0; i < 3; i++) d[i] = ct * frame.r[i] - st * frame.u[i];
            const el = navElevation(frame, d);
            if (el < gElev) { gElev = el; gAngle = th; }
        }
        const a0 = Math.atan2(horizon[0].y - cy, horizon[0].x - cx);
        const a1 = Math.atan2(horizon[horizon.length - 1].y - cy, horizon[horizon.length - 1].x - cx);
        ctx.fillStyle = "#7a4a21";
        ctx.beginPath();
        ctx.moveTo(horizon[0].x, horizon[0].y);
        for (const pt of horizon) ctx.lineTo(pt.x, pt.y);
        for (const pt of rimArcPoints(cx, cy, R, a1, a0, gAngle)) ctx.lineTo(pt[0], pt[1]);
        ctx.closePath();
        ctx.fill();
    } else if (noseElev < 0) {
        // nose pointing straight down: entire visible disk is ground
        ctx.fillStyle = "#7a4a21";
        ctx.beginPath();
        ctx.arc(cx, cy, R, 0, Math.PI * 2);
        ctx.fill();
    }

    // --- horizon line ---
    if (horizon.length >= 2) {
        ctx.strokeStyle = "#e6edf3";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(horizon[0].x, horizon[0].y);
        for (const pt of horizon) ctx.lineTo(pt.x, pt.y);
        ctx.stroke();
    }

    // --- pitch ladder: constant-elevation circles (curved, KSP-style),
    // solid above the horizon, dashed below; numbers near the nose ---
    const noseHeading = (p && p.heading !== null && p.heading !== undefined) ? p.heading : null;
    ctx.lineWidth = 1;
    ctx.font = "9px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let e = -80; e <= 80; e += 10) {
        if (e === 0) continue;
        const arc = navElevArc(frame, cx, cy, R, e, 4);
        if (arc.length < 2) continue;
        ctx.strokeStyle = "#e6edf3";
        if (e < 0) ctx.setLineDash([5, 4]); else ctx.setLineDash([]);
        ctx.beginPath();
        ctx.moveTo(arc[0].x, arc[0].y);
        for (const pt of arc) ctx.lineTo(pt.x, pt.y);
        ctx.stroke();
        ctx.setLineDash([]);
        if (noseHeading !== null && e % 20 === 0) {
            ctx.fillStyle = "#e6edf3";
            for (const dh of [-35, 35]) {
                const pr = navProject(frame, navDir(frame, noseHeading + dh, e), cx, cy, R);
                const dx = pr.x - cx, dy = pr.y - cy;
                if (pr.z > 0.15 && Math.sqrt(dx * dx + dy * dy) < R * 0.88) {
                    ctx.fillText(Math.abs(e).toString(), pr.x, pr.y);
                }
            }
        }
    }

    // --- compass rose around the equator (KSP-style): ticks every 5°
    // (longer every 10°, longest every 30°), labels every 30° with
    // N/E/S/W at the cardinals — all rotating with the ball ---
    for (let h = 0; h < 360; h += 5) {
        const major = h % 30 === 0;
        const mid = h % 10 === 0;
        const len = major ? 5 : (mid ? 3.5 : 2);
        const p0 = navProject(frame, navDir(frame, h, 0), cx, cy, R);
        const p1 = navProject(frame, navDir(frame, h, len), cx, cy, R);
        if (p0.z > 0 && p1.z > 0) {
            ctx.strokeStyle = major ? "#e6edf3" : "#8b949e";
            ctx.lineWidth = major ? 1.6 : 1;
            ctx.beginPath();
            ctx.moveTo(p0.x, p0.y);
            ctx.lineTo(p1.x, p1.y);
            ctx.stroke();
        }
    }
    const roseCardinals = { 0: "N", 90: "E", 180: "S", 270: "W" };
    for (let h = 0; h < 360; h += 30) {
        const pr = navProject(frame, navDir(frame, h, 9), cx, cy, R);
        if (pr.z > 0.05) {
            const label = roseCardinals[h] !== undefined ? roseCardinals[h] : String(h);
            ctx.fillStyle = "#e6edf3";
            ctx.font = (roseCardinals[h] !== undefined ? "bold 10px " : "9px ") + "sans-serif";
            ctx.fillText(label, pr.x, pr.y);
        }
    }

    ctx.restore();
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

    // Interior: orthographic projection through the executor-emitted
    // frame vectors when available (KSP-style curved horizon + equator
    // compass rose); legacy linear interior otherwise.
    const navFrame = hasData ? buildNavFrame(p) : null;
    if (navFrame) {
        drawNavballInteriorOrtho(ctx, navFrame, cx, cy, radius, p);
    } else {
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
    }

    // Ball outline
    ctx.strokeStyle = "#30363d";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(cx, cy, radius, 0, Math.PI * 2);
    ctx.stroke();

    // --- Prograde / retrograde markers (ship-frame components) ---
    // Frame follows navMode (KSP-style ORBIT/SURFACE); retrograde is the
    // exact negation. Hidden when the selected frame's vector is ~zero
    // (e.g. SURFACE mode at rest on the pad). Falls back to the orbital
    // components when surf_* is absent (older executors).
    if (hasData) {
        let px = null, py = null, pz = null;
        if (navMode === "SURFACE" && p.surf_x !== null && p.surf_x !== undefined) {
            px = p.surf_x; py = p.surf_y; pz = p.surf_z;
        } else if (p.prog_x !== null && p.prog_x !== undefined) {
            px = p.prog_x; py = p.prog_y; pz = p.prog_z;
        }
        if (px !== null) {
            const mag = Math.sqrt(px * px + py * py + pz * pz);
            if (mag > 0.5) {
                drawDirMarker(ctx, cx, cy, radius, px, py, pz, "#3fb950", "P");
                drawDirMarker(ctx, cx, cy, radius, -px, -py, -pz, "#d29922", "R");
            }
        }
    }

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

    // --- Selected heading bug (jet-style target square on the ring) ---
    // Follows the HDG dial (cmdDial.heading) — the pilot-selected heading.
    const tgtHdg = ((cmdDial.heading % 360) + 360) % 360;
    const bugAng = (tgtHdg - heading - 90) * Math.PI / 180;
    const bugCos = Math.cos(bugAng), bugSin = Math.sin(bugAng);
    const bx = cx + bugCos * ringR;
    const by = cy + bugSin * ringR;
    ctx.strokeStyle = "#58a6ff";
    ctx.lineWidth = 2;
    ctx.strokeRect(bx - 4, by - 4, 8, 8);
    ctx.beginPath();
    ctx.moveTo(cx + bugCos * (ringR - 11), cy + bugSin * (ringR - 11));
    ctx.lineTo(cx + bugCos * (ringR - 5), cy + bugSin * (ringR - 5));
    ctx.stroke();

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

    // On-glass attitude readouts (PFD style, top corners)
    if (hasData) {
        ctx.font = "bold 10px sans-serif";
        ctx.fillStyle = "#e6edf3";
        ctx.textBaseline = "top";
        ctx.textAlign = "left";
        ctx.fillText("PITCH " + (pitch >= 0 ? "+" : "") + pitch.toFixed(1) + "°", 6, 4);
        ctx.textAlign = "right";
        ctx.fillText("ROLL " + (roll >= 0 ? "+" : "") + roll.toFixed(1) + "°", width - 6, 4);
        ctx.textAlign = "left";
        ctx.textBaseline = "alphabetic";
    }

    if (!hasData) {
        drawNoData(ctx, width, height, "No attitude data");
    }
}

// ---- Ascent profile: altitude vs DOWNRANGE + ballistic prediction ----

const KERBIN_RADIUS = 600000;
const KERBIN_G0 = 9.81;

// Great-circle distance between two lat/lon fixes on Kerbin (meters).
function haversineM(lat1, lon1, lat2, lon2) {
    const dLat = (lat2 - lat1) * Math.PI / 180;
    const dLon = (lon2 - lon1) * Math.PI / 180;
    const a = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
        Math.cos(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) *
        Math.sin(dLon / 2) * Math.sin(dLon / 2);
    return 2 * KERBIN_RADIUS * Math.asin(Math.min(1, Math.sqrt(a)));
}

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
        s.payload.met !== null && s.payload.met !== undefined &&
        s.payload.lat !== null && s.payload.lat !== undefined &&
        s.payload.lon !== null && s.payload.lon !== undefined);
    if (samples.length < 2) {
        drawNoData(ctx, width, height, "Waiting for telemetry...");
        return;
    }

    // Cumulative downrange per sample (meters, 0 at the first sample),
    // from great-circle distances between consecutive lat/lon fixes.
    const dists = [0];
    for (let i = 1; i < samples.length; i++) {
        const a = samples[i - 1].payload, b = samples[i].payload;
        dists.push(dists[i - 1] + haversineM(a.lat, a.lon, b.lat, b.lon));
    }

    // --- phase segmentation: show ONLY the ascent segment (0 -> 100 km)
    // or ONLY the descent segment (atmosphere entry at 70 km -> ground).
    // The exo-atmospheric "between" is never drawn, and the two phases
    // are never mixed in one view. ---
    const ALT_ATM = 70000;   // Kerbin atmosphere top — descent starts here
    // Last 70 km crossing and its direction (up = ascent, down = descent)
    let crossIdx = -1, crossDown = false;
    for (let i = 1; i < samples.length; i++) {
        const a0 = samples[i - 1].payload.alt_asl, a1 = samples[i].payload.alt_asl;
        if (a0 === null || a0 === undefined || a1 === null || a1 === undefined) continue;
        if (a0 < ALT_ATM && a1 >= ALT_ATM) { crossIdx = i; crossDown = false; }
        else if (a0 >= ALT_ATM && a1 < ALT_ATM) { crossIdx = i; crossDown = true; }
    }
    const latest = samples[samples.length - 1].payload;
    const descentView = crossDown && latest.alt_asl < ALT_ATM;

    let viewStart = 0, viewEnd = samples.length;
    let frozen = false;   // segment complete, current state beyond it
    if (descentView) {
        // include the last above-70km fix so the trace starts at entry
        viewStart = Math.max(0, crossIdx - 1);
    } else {
        // ascent segment: start -> first 100 km crossing; if 100 km was
        // never reached: -> apex when past it, else -> now (ascending)
        let end = samples.findIndex(s => s.payload.alt_asl >= PANEL_ORBIT_ALT);
        if (end < 0) {
            let maxAlt = -Infinity, maxIdx = samples.length - 1;
            samples.forEach((s, i) => {
                if (s.payload.alt_asl > maxAlt) { maxAlt = s.payload.alt_asl; maxIdx = i; }
            });
            end = (latest.alt_asl < maxAlt) ? maxIdx : samples.length - 1;
        }
        viewEnd = end + 1;
        frozen = viewEnd < samples.length;
    }
    const viewSamples = samples.slice(viewStart, viewEnd);
    if (viewSamples.length < 2) {
        drawNoData(ctx, width, height, "Waiting for telemetry...");
        return;
    }
    // Downrange rebased to the view start (descent view starts at 0)
    const xBase = dists[viewStart];
    const vd = dists.slice(viewStart, viewEnd).map(d => d - xBase);

    // Phase label on the panel
    const titleEl = document.getElementById("ascent-title");
    const title = descentView ? "DESCENT PROFILE" : "ASCENT PROFILE";
    if (titleEl && titleEl.textContent !== title) titleEl.textContent = title;

    const nowMet = latest.met;
    const curAlt = Math.max(latest.alt_asl, 0);
    const viewCurAlt = Math.max(viewSamples[viewSamples.length - 1].payload.alt_asl, 0);
    const curDist = vd[vd.length - 1];
    const velVert = latest.vel_vert || 0;
    const velSurf = latest.vel_surface || 0;
    // horizontal (downrange) speed in the surface frame
    const velHoriz = Math.sqrt(Math.max(0, velSurf * velSurf - velVert * velVert));
    const status = latest.status || "";
    const apo = (latest.apo !== null && latest.apo !== undefined && latest.apo > 0) ? latest.apo : null;
    const peri = (latest.peri !== null && latest.peri !== undefined && latest.peri > 0) ? latest.peri : null;

    // --- ballistic prediction (engines off), numeric integration with
    // altitude-varying gravity. Not drawn in orbit (centrifugal support
    // is not modeled), when landed/prelaunch/splashed, or in a frozen
    // view (the prediction describes current state, not the segment). ---
    const canPredict = !frozen && status !== "ORBITING" && status !== "PRELAUNCH" &&
                       status !== "LANDED" && status !== "SPLASHED";
    const pred = [];
    let impactT = null;
    let impactDist = null;
    let predApex = curAlt;
    let predMaxDist = curDist;
    if (canPredict) {
        // gravity integration + constant horizontal speed (no drag or
        // thrust modeled — same simplification as the time-based version)
        let h = curAlt, v = velVert, t = nowMet, d = curDist;
        const dt = 1.0;
        for (let i = 0; i < 600; i++) {
            v -= gravityAt(h) * dt;
            h += v * dt;
            d += velHoriz * dt;
            t += dt;
            if (h > predApex) predApex = h;
            if (d > predMaxDist) predMaxDist = d;
            if (h <= 0) { pred.push({ d, h: 0 }); impactT = t; impactDist = d; break; }
            pred.push({ d, h });
            if (v < 0 && h < curAlt * 0.5 && pred.length > 30) break;
            if (t - nowMet > 240) break;
        }
    }

    // --- ranges: X = downrange (nice round steps), Y = altitude ---
    // Scan the whole shown segment so nothing crops off the top or
    // right edge (e.g. the 70 km entry point of a descent view whose
    // current altitude is already down at 30 km).
    let flownMaxAlt = 0;
    let flownMaxDist = 0;
    for (let i = 0; i < viewSamples.length; i++) {
        const p = viewSamples[i].payload;
        if (p.alt_asl !== null && p.alt_asl !== undefined && p.alt_asl > flownMaxAlt) {
            flownMaxAlt = p.alt_asl;
        }
        if (vd[i] > flownMaxDist) flownMaxDist = vd[i];
    }
    const rawMaxDist = Math.max(curDist, predMaxDist, flownMaxDist, 500);
    const xStep = niceStep(rawMaxDist, 4);
    const xMax = Math.ceil(rawMaxDist / xStep) * xStep;
    // In a frozen view only the segment's own data sets the scale —
    // current-state values (altitude, apoapsis, prediction) belong to
    // the "between" and would squash the shown segment.
    const hMax = Math.max(!frozen && apo ? apo * 1.12 : 0,
                          viewCurAlt * 1.25,
                          !frozen ? predApex * 1.08 : 0,
                          flownMaxAlt * 1.08, 200);

    const X = (d) => pad.left + (d / xMax) * plotW;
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
    if (!frozen && apo !== null && apo <= hMax) {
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
    if (!frozen && peri !== null && peri <= hMax) {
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

    // --- "now" separator (at current downrange) — live views only ---
    const xNow = X(curDist);
    if (!frozen) {
        ctx.strokeStyle = "#30363d";
        ctx.setLineDash([2, 3]);
        ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(xNow, pad.top); ctx.lineTo(xNow, pad.top + plotH); ctx.stroke();
        ctx.setLineDash([]);
    }

    // --- flown trace ---
    ctx.strokeStyle = "#58a6ff";
    ctx.lineWidth = 2;
    ctx.beginPath();
    viewSamples.forEach((s, i) => {
        const x = X(vd[i]);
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
        pred.forEach(p => ctx.lineTo(X(p.d), Y(p.h)));
        ctx.stroke();
        ctx.setLineDash([]);

        if (impactT !== null) {
            const xi = X(impactDist), yi = Y(0);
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

    // --- current position marker — live views only ---
    if (!frozen) {
        const xCur = X(curDist), yCur = Y(curAlt);
        ctx.fillStyle = "#f0883e";
        ctx.beginPath(); ctx.arc(xCur, yCur, 4, 0, Math.PI * 2); ctx.fill();
        ctx.font = "bold 11px sans-serif";
        const rightSide = xCur > width * 0.7;
        ctx.textAlign = rightSide ? "right" : "left";
        ctx.fillText(fmtAlt(curAlt), rightSide ? xCur - 8 : xCur + 8, yCur - 8);
        ctx.textAlign = "left";
    }

    // --- downrange labels (X axis) + vertical gridlines ---
    ctx.fillStyle = "#8b949e";
    ctx.font = "9px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    for (let d = 0; d <= xMax + 1; d += xStep) {
        const x = X(d);
        if (d > 0) {
            ctx.strokeStyle = "#21262d";
            ctx.lineWidth = 1;
            ctx.beginPath(); ctx.moveTo(x, pad.top); ctx.lineTo(x, pad.top + plotH); ctx.stroke();
        }
        ctx.fillText(d === 0 ? "0" : fmtAlt(d), x, height - 16);
    }
    // "now" caption under the separator — live views only
    if (!frozen) ctx.fillText("now", xNow, height - 6);
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
}

// Redraw plots periodically and on resize
setInterval(redrawAllPlots, 2000);
window.addEventListener("resize", redrawAllPlots);
