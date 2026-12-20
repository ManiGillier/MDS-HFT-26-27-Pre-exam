# KMC — kOS Mission Control

**PVL topic:** KSP with kOS — Telemetry and control of the rocket — Idempotent command delivery
**Course:** Modern Distributed Systems, HFT Stuttgart, WS 2026/27
**Team:** _GitHub handle only_

Live telemetry dashboard for Kerbal Space Program 1 vessels running kOS.
A Kerboscript executor on the vessel's CPU prints telemetry over kOS's
built-in telnet server; a Python bridge parses the terminal stream and
forwards it to a FastAPI backend; a vanilla JS dashboard renders it live.

**Current milestone: telemetry only.** Command delivery (durable outbox +
idempotent consumer) is milestone 2.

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
| `executor.ks` | Kerboscript | — | Prints telemetry JSON at ~1 Hz on the vessel's kOS CPU |
| `bridge` | Python 3.13 (stdlib only) | — | Telnet client: attach, parse stream, POST telemetry |
| `core-api` | Python 3.13 / FastAPI | 8000 | Telemetry ingestion → Postgres, WebSocket broadcast |
| `db` | PostgreSQL 16 | internal | Telemetry time series storage |
| `web` | Python 3.13 (stdlib) + vanilla JS | 8080 | Static dashboard + /api reverse proxy |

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
| `g_force` | `SHIP:SENSORS:ACC:MAG / 9.81` | g |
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
├── executor.ks               # Kerboscript telemetry producer (runs in-game)
├── bridge/                   # telnet → core-api
│   ├── Dockerfile
│   ├── telnet_client.py      # minimal telnet (IAC, XTERM, NAWS)
│   ├── parser.py             # escape stripping + sentinel framing
│   ├── bridge.py             # main service
│   └── tests/test_parser.py  # 17 unit tests
├── core-api/                 # FastAPI backend
│   ├── Dockerfile
│   ├── main.py               # REST + WebSocket
│   ├── db.py                 # Postgres access
│   └── schema.sql            # telemetry table
├── web/                      # dashboard
│   ├── Dockerfile
│   ├── server.py             # static + /api proxy
│   ├── index.html
│   ├── app.js                # WebSocket client
│   ├── dashboard.js          # canvas plots
│   └── style.css
├── scripts/
│   └── telnet-probe.py       # standalone validation tool
└── docs/
    └── validation.md         # in-game checklist + results
```

## Ports

| Port | Service | Exposure |
|---|---|---|
| 5410 | kOS telnet (game side) | loopback only (127.0.0.1) |
| 8000 | core-api HTTP/WS | published (localhost) |
| 8080 | web dashboard | published (localhost) |
| 5432 | PostgreSQL | internal Docker network only |

## Roadmap

- [x] **Milestone 1:** Telemetry dashboard (this release)
- [ ] **Milestone 2:** Durable outbox + idempotent command delivery
      (STAGE/ABORT/GUIDE/THROTTLE via `TERMINAL:INPUT`)
- [ ] **Milestone 3:** Chaos mode (drop ACKs, kill bridge) + recorded demo
- [ ] **Milestone 4:** Manual guidance from UI (heading/pitch dials)
- [ ] **Milestone 5 (stretch):** UI-drawn ascent curve, server-side guidance

## How AI was used

Most of the code, configuration, and documentation was written by an AI
assistant (Mistral Vibe). The human chose the topic and architecture, made
the design decisions, ran and tested every part in-game, and reviewed the
code. See `docs/validation.md` for the human in-game verification record.

## License

MIT. kOS is used as a mod dependency (not redistributed). KSP is not
redistributed.
