# KMC — kOS Mission Control

**PVL topic:** KSP with kOS — Telemetry and control of the rocket — Idempotent command delivery
**Course:** Modern Distributed Systems, HFT Stuttgart, WS 2026/27
**Team:** _GitHub handle only_

Live telemetry dashboard + command control for Kerbal Space Program 1
vessels running kOS. A Kerboscript executor on the vessel's CPU prints
telemetry over kOS's built-in telnet server and executes order lines
typed into its terminal input; a Python bridge parses the terminal
stream, forwards telemetry, and types commands; a FastAPI backend runs
a durable outbox with idempotent delivery (Pattern A); a vanilla JS
dashboard renders everything live.

**Current milestone: 2 — telemetry + durable outbox + idempotent
command delivery (STAGE / ABORT / GUIDE / THROTTLE), validated
end-to-end with the real game.** Chaos mode is milestone 3.

## One command

```bash
docker compose up --build
```

Then open **http://localhost:8080** for the dashboard.

## Architecture

```text
        user's PC                                    containers (Docker)
 ┌──────────────────────────┐       ┌──────────────────────────────────────────┐
 │ KSP 1 + kOS              │       │  web (:8080)                             │
 │  vessel kOS CPU          │◄──────┤    static files + /api proxy             │
 │  executor.ks             │       │        │                                 │
 │  - prints <<< {json} >>> │       │        ▼  HTTP/WS                        │
 │    at ~1 Hz              │       │  core-api (:8000) ──► PostgreSQL (:5432) │
 │                          │       │   - telemetry ingestion                  │
 │                          │       │   - WebSocket broadcast                  │
 └──────────▲───────────────┘       │        ▲                                 │
            │ telnet 127.0.0.1:5410 │  ┌─────┴──────┐                          │
            │ (host.docker.internal │  │   bridge   │  minimal telnet client   │
            │  from container)      │  │  - attach menu                        │
            └───────────────────────►│  │  - XTERM strip + sentinel parsing    │
                                     │  │  - POST telemetry to core-api        │
                                     │  └────────────┘                          │
                                     └──────────────────────────────────────────┘
```

| Service | Technology | Port | Responsibility |
|---|---|---|---|
| `executor.ks` + `boot.ks` | Kerboscript | — | Telemetry JSON at ~1 Hz + order execution via `TERMINAL:INPUT` (ACK/NAK, dedup); auto-starts on CPU boot |
| `bridge` | Python 3.13 (stdlib only) | — | Telnet client: attach, parse stream, POST telemetry; polls core-api for SENT commands, types order lines, reports ACK/NAK |
| `core-api` | Python 3.13 / FastAPI | 8000 | Telemetry ingestion → Postgres, command outbox + dispatcher state machine, WebSocket broadcast |
| `db` | PostgreSQL 16 | internal | Telemetry time series + command outbox + meta (boot id) |
| `web` | Python 3.13 (stdlib) + vanilla JS | 8080 | Static dashboard + /api reverse proxy |

## Command path (Pattern A — durable outbox + idempotent delivery)

```text
UI button ──► POST /api/commands ──► commands table (PENDING)
                                         │ dispatcher (500 ms tick)
                                         ▼ (bridge heartbeat + game link up)
                                     SENT ──► GET /api/bridge/poll ──► bridge
                                         │                        │ types
                                         │                        ▼ telnet
                                         │                   executor.ks
                                         │                   (TERMINAL:INPUT,
                                         │                    dedup list)
                                         │                        │ PRINT
                                         │                        ▼
                                     ACKED ◄── POST /api/bridge/ack ◄── bridge parses
                                         │
                    ACK timeout 5 s / NAK / bridge loss ──► PENDING (backoff
                    1s,2s,4s… cap 30 s, max 5 attempts ──► FAILED)
```

- **At-least-once delivery**: a command may be typed more than once
  (ACK lost, bridge crash, timeout). Rows stuck in SENT return to
  PENDING on core-api/bridge restart.
- **Exactly-once effect for event verbs** (STAGE/ABORT): the executor
  keeps a 32-entry cmdId dedup list; a redelivered id is not re-executed
  and gets `ACK <id> DUP`. State verbs (GUIDE/THROTTLE) are idempotent
  by nature (re-applying the same lock is harmless).
- **Offline queueing**: while the bridge or game link is down, rows
  stay PENDING and flush in order when the link returns.
- Order line format typed into the terminal: `<VERB> <cmdId> [args]`
  (cmdId = 8 hex chars). See [docs/protocol.md](docs/protocol.md).

### Dashboard command panel

- **STAGE button alert**: when the current stage is spent (`dv_stage`
  ≤ 5 m/s) but the rocket still has delta-v (`dv_total` > 5 m/s), the
  STAGE button blinks red/white (1 Hz CSS animation) as a "stage now"
  indicator; it stops as soon as you stage or the condition clears.
  Thresholds are the `DV_STAGE_EMPTY` / `DV_ROCKET_MIN` constants in
  `web/dashboard.js`.
- **Guide buttons** (PROGRADE / RETROGRADE / UP / KILL) send immediately;
  the button matching the executor's current `steering` mode stays
  highlighted, with a `steering: <mode>` readout. KILL releases the
  steering lock entirely (`UNLOCK STEERING` — back to manual control /
  SAS), so afterwards no button stays lit and the readout shows `NONE`.
  PROGRADE/RETROGRADE follow the NAV frame mode: in SURFACE mode the
  UI sends `SURFPROGRADE`/`SURFRETROGRADE` and the executor locks to
  the surface-frame velocity vector (KSP SAS behavior). The lock
  expression reads two globals that the executor's main loop refreshes
  every iteration (kOS re-evaluates cooked locks each physics tick), so
  the ship continuously tracks the turning velocity vector; below
  0.5 m/s surface speed the last direction is held (attitude hold).
- **ABORT** is a full panic button: it triggers KSP's own abort action
  group (`ABORT ON.` — the in-game Abort button / Backspace; configure
  abort actions on the ship in the editor, e.g. escape tower), moves
  the throttle lever to 0 (persists after power-off), ACKs, then powers
  the kOS computer off (`SHUTDOWN`) — all steering/throttle locks die
  with the program. Telemetry stops (link shows DOWN); reboot the CPU
  to restart the executor via boot.ks.
- **Three attitude dials** (heading / pitch / roll) are drag-to-set;
  400 ms after the last change they auto-send
  `GUIDE HEADING <h> <p> <r>` (no SET button). Heading dial is a compass
  (N/E/S/W), pitch dial has the horizon at 3/9 o'clock (+90 top, −90
  bottom), roll dial is 0 at top, clockwise positive. **Pitch is
  unclamped** (full −90…+90 dial range passes through core-api and the
  executor untouched — authorized deviation from PLAN 4.3's [-10, 90]
  clamp, 2026-12-20; executor v0.8.3). Heading [0, 360] and roll
  [-180, 180] clamps remain, matching the dial ranges.
- **Throttle slider** auto-sends `THROTTLE <v>` 400 ms after the last
  change (no SET button).
- **Navball** shows prograde (green `P`) and retrograde (yellow `R`)
  markers projected from the ship-frame prograde vector (rim-clamped at
  45% alpha when behind the sphere), plus a jet-style heading bug
  (cyan square) at the dial-selected heading. Pitch/roll readouts are
  drawn on-glass at the ball's top corners. The markers follow the
  **NAV frame mode** (ORBIT uses `prog_*`, SURFACE uses `surf_*`;
  hidden when the selected frame's vector is zero, e.g. SURFACE at
  rest on the pad; falls back to orbital with older executors).
  The ball interior is a geometrically correct orthographic projection
  through the executor-emitted frame vectors (`axes`/`ref`): curved
  KSP-style horizon that stays visible up to 90° pitch, curved pitch
  ladder (solid above / dashed below the horizon), and an equator
  **compass rose** (ticks every 5°, labels every 30° with N/E/S/W)
  rotating with the ball. Older executors (no `axes`/`ref`) fall back
  to the legacy linear interior.
- **Contextual attitude panel** next to the navball: **both** profiles
  are always visible, stacked — the active one big on top, the other
  small below; at 100 km ASL they swap sizes and positions (CSS mode
  classes, active label highlighted). Ascent profile: altitude vs
  downrange + ballistic prediction, auto-scaled to the shown segment
  so no data ever crops off the edges. It is **phase-segmented**:
  either the ascent (launch -> first 100 km crossing; if 100 km is
  never reached, up to the apex) or the descent (atmosphere entry at
  70 km -> ground, downrange re-based to 0 at entry) — the
  exo-atmospheric "between" is never drawn and the phases never mix.
  A completed (frozen) segment hides the now-marker, prediction and
  apo/peri lines, which describe current state rather than the
  segment; the panel title reads ASCENT PROFILE / DESCENT PROFILE.
  Orbital profile: the orbit
  diagram derives the ellipse from apo/peri alone (no clamping):
  sub-orbital arcs whose periapsis lies inside Kerbin are drawn KSP
  map-view style — full ellipse with Kerbin occluding the sub-surface
  part, "Pe below surface" label, no periapsis marker. The vessel dot
  sits at its true position from true anomaly and always lies exactly
  on the ellipse; an impact trajectory (periapsis deep enough that the
  ellipse would not close) shows an "Impact trajectory" notice instead.

### Chaos panel (PLAN 5.5 — demo instrument)

Bottom-right cell of the bottom row. Arms fault injection to
demonstrate the idempotent-delivery pattern live:

- **Drop next ACK** (one-shot): the bridge swallows the next ACK — the
  command row stays SENT, the dispatcher times out (5 s) and
  redelivers, the executor answers `ACK DUP` (dedup by command id) →
  **delivered twice, executed once**. Counters: redeliveries +1,
  deduped +1.
- **Drop next cmd** (one-shot): the bridge skips typing the next
  command — the row stays SENT until the ACK timeout redelivers it
  (retry/backoff demonstrated).
- **ACK drop: off/10/25/50%** (persistent): drops each ACK with
  probability p.
- Flags ride from core-api to the bridge in the poll response;
  one-shots stay armed server-side until the bridge consumes them and
  POSTs the clear back (accurate UI state). All actions are timestamped
  in the core-api and bridge logs. Everything defaults to **off**.
- « Kill bridge » is an operator action (`docker compose stop bridge`),
  not a UI button — see the demo script.

Recorded demo script: [docs/demo-script.md](docs/demo-script.md).

### PFD layout (single screen)

The dashboard is a single-screen Primary Flight Display inspired by
airliner PFDs and rocket telemetry webcasts — everything fits a
standard window without page scroll (100vh CSS grid; very short
windows fall back to scrolling):

- **Top bar**: vessel status, mission-elapsed-time clock, stage,
  session stats, connection LED.
- **FMA strip** (flight mode annunciators): active steering mode
  (green when locked), throttle %, dynamic pressure, G-force — plus the
  **NAV: ORBIT/SURFACE toggle** (KSP-style navball frame mode, click to
  switch, persisted in localStorage).
- **Velocity tape** (left of the navball) and **altitude tape with
  VSI strip** (right): airliner-style scrolling tapes with the current
  value in a center box; surface velocity / AGL as sub-lines. The
  velocity tape follows the NAV mode: selected frame's speed in the
  box (VORB/VSUR title), the other frame as sub-line.
- **Heading ribbon** under the navball: scrolling compass tape with
  the current heading in a center box and the dial-selected heading
  bug.
- **PiP insets** overlapping the navball's lower corners: ground track
  (with lat/lon) on the left, contextual ascent/orbit panel on the
  right. The ascent profile plots **altitude vs downrange** (horizontal
  distance accumulated from lat/lon great-circle legs, Kerbin R =
  600 km) with the ballistic prediction extended at constant horizontal
  speed — the classic gravity-turn plot, not altitude vs time.
- **Systems column** (right edge): apoapsis/periapsis, delta-v
  (total/stage/vac), fuel + oxidizer bars, mass, thrust.
- **Strip chart** (full width): altitude vs time with ballistic
  prediction.
- **Command bar**: event/guide buttons, the three attitude dials,
  throttle slider.
- **Bottom row**: command console + durable outbox + **chaos panel**
  side by side.

### Control sync (reload / new craft)

The command dials and throttle slider never show hardcoded defaults
after load. The first telemetry sample with real data initializes them:

- **UI reload**: dials take the executor's *commanded* HEADING target
  (`cmd_h/p/r`) when steering is in HEADING mode — the actual attitude
  may still be slewing toward it — otherwise the actual attitude;
  the slider takes the actual throttle. With older executors (no
  `cmd_*` fields) it falls back to actual values.
- **New craft load** (boot reset broadcast): the sync re-arms and the
  dials/slider take the new craft's state from its first samples.
- **User input wins**: once you touch a dial or the slider, telemetry
  sync stops for that session (until the next craft reset).

## Telemetry fields

All suffixes verified against the KSP-KOS/KOS `develop` branch documentation.

| Field | kOS suffix | Unit |
|---|---|---|
| `ut` | `TIME:SECONDS` | s (universal time) |
| `met` | `TIME:SECONDS - missionStart` | s (mission elapsed) |
| `alt_asl` | `SHIP:ALTITUDE` | m |
| `alt_agl` | `ALT:RADAR` | m |
| `vel_orbit` | `SHIP:VELOCITY:ORBIT:MAG` | m/s |
| `vel_surface` | `SHIP:VELOCITY:SURFACE:MAG` | m/s |
| `vel_vert` | `SHIP:VERTICALSPEED` | m/s |
| `apo` | `SHIP:ORBIT:APOAPSIS` | m |
| `peri` | `SHIP:ORBIT:PERIAPSIS` | m |
| `incl` | `SHIP:ORBIT:INCLINATION` | deg |
| `ecc` | `SHIP:ORBIT:ECCENTRICITY` | — |
| `lat` / `lon` | `SHIP:LATITUDE` / `SHIP:LONGITUDE` | deg |
| `throttle` | `THROTTLE` | 0..1 |
| `stage` | `STAGE:NUMBER` | — |
| `status` | `SHIP:STATUS` | string |
| `mass` | `SHIP:MASS` | t |
| `thrust` | `SHIP:THRUST` | kN |
| `q` | `SHIP:Q` | atm |
| `dv_total` | `SHIP:DELTAV:CURRENT` | m/s |
| `dv_stage` | `STAGE:DELTAV:CURRENT` | m/s |
| `dv_total_vac` | `SHIP:DELTAV:VACUUM` | m/s |
| `fuel` / `fuel_max` | `STAGE:RESOURCESLEX["LiquidFuel"]` | units |
| `oxidizer` / `oxidizer_max` | `STAGE:RESOURCESLEX["Oxidizer"]` | units |
| `solid_fuel` / `solid_fuel_max` | `STAGE:RESOURCESLEX["SolidFuel"]` | units |
| `g_force` | thrust / (mass × 9.81) — thrust-only G (no ACC sensor needed) | g |
| `pitch` / `heading` / `roll` | `SHIP:FACING` + vector math (`VANG`/`VXCL`/`VDOT`/`VCRS`) | deg |
| `steering` | executor steering mode: `NONE` `PROGRADE` `RETROGRADE` `UP` `KILL` `HEADING` | string |
| `cmd_h` / `cmd_p` / `cmd_r` | last commanded HEADING target (the executor's actual steering lock) — a reloaded UI shows these on the dials when `steering` is `HEADING`, instead of the mid-slew actual attitude | deg |
| `ta` | `SHIP:ORBIT:TRUEANOMALY` — vessel position on orbit diagram | deg |
| `prog_x` / `prog_y` / `prog_z` | prograde direction in ship frame, **orbital frame** (`PROGRADE:VECTOR` projected on ship right/up/forward via `VDOT`) — navball markers in ORBIT mode | unit vector |
| `surf_x` / `surf_y` / `surf_z` | prograde direction in ship frame, **surface frame** (`SHIP:VELOCITY:SURFACE:NORMALIZED` projected the same way; zero vector at rest) — navball markers in SURFACE mode | unit vector |
| `axes` | ship right / up / forward vectors in world frame — the dashboard projects the navball interior (horizon, pitch ladder, compass rose) through these exact axes so it always agrees with the markers | 3×3 |
| `ref` | horizontal north / horizontal east / local up vectors in world frame — used to build heading/elevation directions for the navball interior | 3×3 |
| `boot` | `TIME:SECONDS` at script start (rounded) — unique per executor start | s |
| `has_atm` | `SHIP:BODY:ATM:EXISTS` | bool |

## Prerequisites

- Docker Desktop (Windows/Mac) or Docker Engine (Linux)
- For live game data: KSP 1 + kOS with telnet enabled and
  "Simulate in Background" ON
- `executor.ks` copied to the vessel's kOS volume

The stack starts without the game — the bridge retries with backoff
and the dashboard shows "waiting for vessel".

## In-game validation

See [docs/validation.md](docs/validation.md) for the step-by-step
checklist. Use the standalone probe to verify the telnet connection:

```bash
python scripts/telnet-probe.py
```

## Project structure

```
kmc/
├── compose.yaml              # one-command start
├── executor.ks               # telemetry + command executor (runs in-game)
├── boot.ks                   # auto-start on CPU boot (CORE:BOOTFILENAME)
├── bridge/                   # telnet ↔ core-api
│   ├── Dockerfile
│   ├── telnet_client.py      # minimal telnet (IAC, XTERM, NAWS)
│   ├── parser.py             # escape stripping + sentinel framing + ACK/NAK
│   ├── bridge.py             # main service (telemetry fwd + command poll/type)
│   └── tests/test_parser.py  # 25 unit tests
├── core-api/                 # FastAPI backend
│   ├── Dockerfile
│   ├── main.py               # REST + WebSocket + dispatcher task
│   ├── db.py                 # Postgres access (telemetry + outbox + meta)
│   ├── dispatcher.py         # outbox state machine (store-duck-typed)
│   ├── test_dispatcher.py    # 8 state-machine tests (fake store)
│   └── schema.sql            # telemetry + commands + meta tables
├── web/                      # dashboard
│   ├── Dockerfile
│   ├── server.py             # static + /api proxy
│   ├── index.html
│   ├── app.js                # WebSocket client + commands + outbox
│   ├── dashboard.js          # canvas plots + navball
│   └── style.css
├── scripts/                  # dev/validation tools (run on host)
│   ├── telnet-probe.py       # standalone validation probe
│   ├── telnet_run.py         # deploy + run + type commands via telnet
│   ├── telnet_ip_test.py     # IAC IP script-break verification
│   ├── ws_command_test.py    # WS command-event path test
│   └── t_parse.ks            # in-game kerboscript suffix validation
└── docs/
    ├── validation.md         # in-game checklist + results
    └── protocol.md           # wire protocol reference
```

## Ports

| Port | Service | Exposure |
|---|---|---|
| 5410 | kOS telnet (game side) | loopback only (127.0.0.1) |
| 8000 | core-api HTTP/WS | published (localhost) |
| 8080 | web dashboard | published (localhost) |
| 5432 | PostgreSQL | internal Docker network only |

## Roadmap

- [x] **Milestone 1:** Telemetry dashboard (gauges, plots, orbit diagram,
      navball/artificial horizon, boot script auto-start, reset on boot)
- [x] **Milestone 2:** Durable outbox + idempotent command delivery
      (STAGE/ABORT/GUIDE/THROTTLE via `TERMINAL:INPUT`) — validated
      end-to-end with the real game, including ACK-loss → redelivery →
      executor dedup (`ACK DUP`)
- [~] **Milestone 3:** Chaos mode (drop ACKs, kill bridge) + recorded demo
      — chaos panel implemented and unit-tested (see below); the
      recorded demo itself is pending (script: [docs/demo-script.md](docs/demo-script.md))
- [ ] **Milestone 4:** Manual guidance polish (heading/pitch dials,
      target-vs-actual attitude) — dials, steering indicator, navball
      markers implemented and mock-validated; in-flight validation pending
- [ ] **Milestone 5 (stretch):** UI-drawn ascent curve, server-side guidance

## How AI was used

Most of the code, configuration, and documentation was written by an AI
assistant (Mistral Vibe). The human chose the topic and architecture, made
the design decisions, ran and tested every part in-game, and reviewed the
code. See `docs/validation.md` for the human in-game verification record.

## License

MIT. kOS is used as a mod dependency (not redistributed). KSP is not
redistributed.
