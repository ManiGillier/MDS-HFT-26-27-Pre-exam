# KMC — kOS Mission Control

**PVL topic:** KSP with kOS — Telemetry and control of the rocket — Idempotent command delivery
**Course:** Modern Distributed Systems, HFT Stuttgart, WS 2026/27
**Team:** Mani Gillier (GitHub: [ManiGillier](https://github.com/ManiGillier))

Live telemetry dashboard + command control for Kerbal Space Program 1
vessels running kOS. A Kerboscript executor on the vessel's CPU prints
telemetry over kOS's built-in telnet server and executes order lines
typed into its terminal input; a Python bridge parses the terminal
stream, forwards telemetry, and types commands; a FastAPI backend runs
a durable outbox with idempotent delivery (Pattern A); a vanilla JS
dashboard renders everything live.

```bash
docker compose up --build
```

Then open **http://localhost:8080** for the dashboard.

![KMC dashboard just before liftoff](docs/media/pfd-liftoff.png)

*The live dashboard just before liftoff — game-view PiP, navball with
prograde/retrograde markers, ascent + orbital profiles, guidance dials
(heading/pitch/roll), throttle, and the command outbox console with the
chaos panel. Full captioned gallery: [docs/media/](docs/media/).*

**Status (2026-12-21):** milestones 1–2 done and validated in-game
(KSP 1.12.5 build 03190 + kOS v1.6.0.1); milestone 3 chaos mode
implemented, demonstrated live and recorded (video + 9 captioned
screenshots: [docs/media/](docs/media/)); milestone 4 manual-guidance
PFD implemented and verified in flight (tracking convergence capture in
docs/demo.md); phase 3 (server-side guidance) not reached — see
[Possible extensions](#16-possible-extensions).

**Cloning this repo:** the demo video (`docs/media/demo.mp4`, ~34 MB) is
stored with [Git LFS](https://git-lfs.com/). Run `git lfs install` once
**before cloning** (or `git lfs pull` afterwards) — otherwise the video
arrives as a small pointer text file. Everything else is plain git.

## 2. What the system demonstrates, and why

KMC implements the course's **Pattern A — durable outbox + at-least-once
delivery + idempotent consumer** — against a genuinely unreliable
channel: the kOS telnet server, which is a *human terminal*, not an API.

- **Durable outbox.** Every command is first inserted as a `PENDING` row
  in PostgreSQL. Nothing is sent before it is durably stored, so a crash
  of any component never loses a command.
- **At-least-once delivery.** A dispatcher retries with exponential
  backoff until the executor ACKs; rows stuck in `SENT` return to
  `PENDING` on restart. A command may therefore be *delivered* more than
  once (lost ACK, bridge crash, timeout).
- **Idempotent consumer → exactly-once effects.** The executor keeps a
  dedup list of executed command ids: a redelivered `STAGE`/`ABORT` is
  recognized, answered `ACK <id> DUP`, and **not re-executed**. State
  commands (`GUIDE`/`THROTTLE`) are idempotent by nature — re-applying
  the same lock is harmless. The result: **exactly-once *effects***
  over a channel that only guarantees at-least-once *delivery*.

**Why it matters.** On this channel an ACK can be lost after the rocket
has already staged; a naive "send once" design loses commands, a naive
"retry blindly" design double-stages the rocket. The outbox + dedup
combination is what makes remote staging safe — and the chaos panel
(§7, E3) lets you watch the mechanism fail and recover live.

On top of the pattern, the system demonstrates **manual guidance from
the UI through the same mechanism** (phase 2): heading/pitch/roll dials,
prograde/retrograde/up holds, throttle — each an `ACKED` outbox row.
Phase 3 (server-side guidance along a UI-drawn curve) is documented as
a stretch extension, not reached.

## 3. Architecture

```text
        user's PC                                    containers (Docker)
 ┌──────────────────────────┐       ┌──────────────────────────────────────────┐
 │ KSP 1 + kOS              │       │  web (:8080)                             │
 │  vessel kOS CPU          │◄──────┤    static files + /api proxy             │
 │  executor.ks             │       │        │                                 │
 │  - prints <<< {json} >>> │       │        ▼  HTTP/WS                        │
 │  up to 5 Hz              │       │  core-api (:8000) ──► PostgreSQL         │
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

**The game runs outside Docker**, on the user's PC. The containers reach
the kOS telnet server as `host.docker.internal:5410` (Docker Desktop;
on Linux add `extra_hosts: host.docker.internal:host-gateway`).

| Service | Technology | Port | Responsibility |
|---|---|---|---|
| `executor.ks` + `boot.ks` | Kerboscript | — | Telemetry JSON at up to ~5 Hz (gate) + order execution via `TERMINAL:INPUT` (ACK/NAK, dedup); auto-starts on CPU boot |
| `bridge` | Python 3.13 (stdlib only) | — | Telnet client: attach, parse stream, POST telemetry; polls core-api for SENT commands, types order lines, reports ACK/NAK |
| `core-api` | Python 3.13 / FastAPI | 8000 | Telemetry ingestion → Postgres, command outbox + dispatcher state machine, WebSocket broadcast |
| `db` | PostgreSQL 16 | internal | Telemetry time series + command outbox + meta (boot id) |
| `web` | Python 3.13 (stdlib) + vanilla JS | 8080 | Static dashboard + /api reverse proxy |

- **Telemetry path:** executor prints `<<< {json} >>>` on a 5 Hz gate (~3.3 Hz effective measured in flight 2026-12-21 — the print itself is kOS-VM-bound) →
  bridge strips VT100 escapes, extracts sentinel frames → `POST
  /api/telemetry` → session-break detection → Postgres + WebSocket
  broadcast → dashboard.
- **Command path:** UI → `POST /api/commands` → outbox row `PENDING` →
  dispatcher → bridge poll pickup → typed into the kOS terminal →
  executor applies + prints `ACK <id>` → bridge reports → row `ACKED`.
  Full state machine in [section 8](#8-failure-and-recovery-explained).

**Ports that must be open:** game side `127.0.0.1:5410` (loopback only);
frontend `8080` (browser); `8000` core-api (published for debugging);
Postgres `5432` **internal Docker network only**. Details, telnet
attach/framing and session management: [docs/architecture.md](docs/architecture.md).

## 4. Technology stack

| Layer | Technology | What it adds |
|---|---|---|
| Game side | kOS v1.6.0.1 (Kerboscript) on KSP 1.12.5 | Native telnet server + in-game scripting; no extra mods |
| Bridge | Python 3.13, **stdlib only** (own ~150-line telnet client — Python 3.13 removed `telnetlib`) | Zero-dependency telnet parsing/typing service |
| Core API | Python 3.13, FastAPI + psycopg | REST + WebSocket, outbox state machine, Postgres access |
| Database | PostgreSQL 16 (alpine) | Durable outbox + telemetry time series |
| Frontend | Vanilla JS + canvas, served by a Python stdlib server | Single-origin dashboard, no build step, works offline |
| Orchestration | Docker Compose (4 containers) | One-command start |

**Explicit decisions:** **no kRPC** — it would be an easier, more
reliable telemetry source, but the course is about patterns over
*unreliable* channels, and kOS's native telnet is exactly that (plus one
less mod dependency). **No stock SAS** — guidance uses kOS
`LOCK STEERING` so that every guidance action flows through the command
path being demonstrated instead of bypassing it.

## 5. Build, run, test

**Prerequisites**

- Docker Desktop (Windows/Mac) or Docker Engine (Linux)
- [Git LFS](https://git-lfs.com/) only if you want the demo video
  (`docs/media/demo.mp4`): run `git lfs install` before cloning
- For live game data: **KSP 1.12.5 (build 03190) + kOS v1.6.0.1**, with
  telnet enabled and "Simulate in Background" ON
- `executor.ks` and `boot.ks` copied into
  `…/Kerbal Space Program/Ships/Script/` (the kOS archive), and `boot.ks`
  set as the CPU's boot filename so the executor auto-starts on CPU boot

**Run**

```bash
docker compose up --build     # one command; dashboard on :8080
```

**Verify**

```bash
curl http://localhost:8000/api/health    # {"status":"ok", ...}
curl http://localhost:8080/api/stats     # game_connected, counters
python scripts/telnet-probe.py           # standalone telnet probe (game side)
```

**Fresh-start behavior (no game):** the stack starts fine without KSP —
the bridge retries the telnet connection with backoff (1–30 s), the
dashboard shows "waiting for vessel", and commands enqueued meanwhile
stay `PENDING` in the outbox until the game appears (§7, E2).

**Stop:** `docker compose down` (the Postgres volume keeps all data;
`docker compose down -v` also wipes it).

**Tests** (host Python 3.11+, zero dependencies — each file is its own
runner; all passing 2026-12-20):

```bash
python bridge/tests/test_parser.py      # 25 parser tests (escapes, framing, ACK/NAK)
python bridge/tests/test_chaos.py       # chaos-flag propagation bridge ↔ core-api
python core-api/test_dispatcher.py      # outbox state-machine scenarios (fake store)
python core-api/test_session.py         # session-break detection (boot change, rewind)
```

**In-game validation:** step-by-step checklist and results in
[docs/validation.md](docs/validation.md) (telnet transport, telemetry
suffixes, 11/11 command tests, abort sequence, boot/reset behavior).

## 6. Configuration

All services are configured by environment variables in
[`compose.yaml`](compose.yaml); defaults live in the code.

| Variable | Service | Default | Meaning |
|---|---|---|---|
| `KOS_HOST` | bridge | `host.docker.internal` | kOS telnet host (game on the host) |
| `KOS_PORT` | bridge | `5410` | kOS telnet port |
| `CPU_INDEX` | bridge | `1` | CPU number selected in the kOS attach menu |
| `EXECUTOR_SCRIPT` | bridge | `executor` | script name the bridge expects to run |
| `CORE_API_URL` | bridge, web | `http://core-api:8000` | core-api base URL |
| `POLL_INTERVAL` | bridge | `0.3` s | outbox poll / heartbeat period |
| `TYPE_CHAR_DELAY` | bridge | `0.01` s | delay between typed characters |
| `TELEM_FRESHNESS` | bridge | `5.0` s | telemetry age before the executor is considered down |
| `RECONNECT_MIN` / `RECONNECT_MAX` | bridge | `1` / `30` s | telnet reconnect backoff range |
| `LOG_LEVEL` | bridge | `INFO` | log verbosity |
| `DATABASE_URL` | core-api | `postgresql://postgres:kmc@db:5432/kmc` | Postgres DSN |
| `ACK_TIMEOUT` | core-api | `5.0` s | wait for executor ACK before retrying |
| `PORT` | web | `80` (published as `8080`) | web listen port |

**Chaos flags** (milestone 3 demo instrument) are *runtime* state, not
env vars: `POST /api/chaos` with `drop_next_ack`, `drop_next_command`,
`drop_ack_prob` (0..1) — armed from the UI chaos panel. In-memory in
core-api, default **off**, cleared on core-api restart.

## 7. Demonstration

Numbered experiments with goal/steps/expected output/time estimates and
real captures: **[docs/demo.md](docs/demo.md)**. Summary:

| # | Experiment | Time | Status |
|---|---|---|---|
| E1 | Live telemetry end-to-end | 2 min | verified live; screenshot `docs/media/pfd-liftoff.png` (video frame 00:18) |
| E2 | Commands queued while game closed flush on start | 5 min | **verified live 2026-12-20** (automated watcher run, real capture in docs/demo.md) — `scripts/demo-queue-offline.sh` |
| E3 | **Drop-ACK → redelivery → executor dedup → exactly one effect** (centerpiece) | 3 min | **fully verified live 2026-12-20** — state verb (21:19) + event verb `ACK DUP` with in-game exactly-one-staging proof (21:36), captures in docs/demo.md — `scripts/demo-chaos-ack.sh` |
| E4 | Link loss (stop bridge / quit game) → gap → recovery | 3 min | **verified live 2026-12-20** (bridge stop/start real capture in docs/demo.md; quit-game variant listed there, capture still pending) |
| E5 | Manual guidance: `HEADING(90, 80)`, prograde hold, throttle | 5 min | **verified in flight 2026-12-20** (tracking convergence capture in docs/demo.md); PFD frames in the captioned gallery: `docs/media/pfd-liftoff.png` (00:18), `docs/media/circularization-prograde.png` (05:03) |
| E6 | UI-drawn curve, server-side guidance (phase 3) | — | not reached — see §16 |

Real captures are quoted inline in docs/demo.md and
[docs/protocol.md](docs/protocol.md#example-session-real-captures)
(telemetry frame, `ACK`/`NAK`/`DUP` lines, service logs, attach-menu
noise). **Nothing is invented** — experiments not yet captured live are
labeled *capture pending*. Recorded-demo procedure:
[docs/demo-script.md](docs/demo-script.md). **Recorded demo video**:
[docs/media/demo.mp4](docs/media/demo.mp4) — a flight with takeoff,
chaos test, live game view and landing (recorded 2026-12-21, ~34 MB);
9 captioned screenshots extracted from the video (frames at
00:18-10:02; caption table in [docs/media/README.md](docs/media/README.md)).

## 8. Failure and recovery, explained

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
- **Latest-wins for state commands** (bug fix 2026-12-20, found in live
  flight): a stale state row is never (re)sent when a **newer row of the
  same channel** (same verb) is already ACKed — it is marked
  `SUPERSEDED` instead. Without this, a lost ACK on an old `THROTTLE 1.0`
  let the zombie redelivery overwrite a newer ACKed `THROTTLE 0`
  mid-ascent (full incident record: [docs/validation.md](docs/validation.md)
  §6). Event verbs are never superseded — each staging is a distinct
  effect, deduped by the executor.
- **Offline queueing**: while the bridge or game link is down, rows
  stay PENDING and flush in order when the link returns.
- **Canonical crash scenario** (the reason for the pattern): the
  executor stages the rocket and prints `ACK <id>`, but the bridge
  crashes before the ACK reaches core-api. On restart the row is still
  `SENT` → returns to `PENDING` → redelivered → the executor recognizes
  the id, answers `ACK <id> DUP`, and does **not** stage again. One
  effect, two deliveries — without any distributed transaction.
- **Session breaks** (new flight vs. old data): a flight session is
  identified by the executor's `boot` id (game UT at start). A changed
  boot id — or a **game-clock rewind** (revert/load save) with an
  unchanged boot id — clears old telemetry and broadcasts a reset to
  all dashboards (`core-api/session.py`, unit-tested). Residual edge in
  §13.

**Guarantee statement:** at-least-once delivery; exactly-once *effect*
for event commands via executor-side dedup; state commands idempotent by
nature **and latest-wins** (a stale redelivery never overwrites a newer
ACKed command of the same channel — rows are marked `SUPERSEDED`);
no command lost across any single-component crash.

## 9. Protocol reference

Game-side wire format (full reference + real example session:
[docs/protocol.md](docs/protocol.md)):

| Frame / order line | Meaning |
|---|---|
| `<<< {json} >>>` | telemetry sample, 5 Hz gate / ~3.3 Hz effective (fields: Appendix A) |
| `ACK <id>` / `ACK <id> DUP` / `NAK <id> <reason>` | order applied / duplicate not re-executed / rejected (`badverb` `badargs` `badnum` …) |
| `STAGE <id>` · `ABORT <id>` | event commands — dedup by id |
| `GUIDE <id> PROGRADE·RETROGRADE·SURFPROGRADE·SURFRETROGRADE·UP·KILL` | state — steering locks (surface variants track the surface velocity vector) |
| `GUIDE <id> HEADING <h> <p> [<r>]` | state — `LOCK STEERING TO HEADING(h, p[, r])` |
| `THROTTLE <id> <v>` | state — `LOCK THROTTLE TO v` |

`id` is 8 hex chars generated by core-api. Orders are typed into the
terminal CR-terminated at ~10 ms/char; the executor drains the input buffer each frame via
`TERMINAL:INPUT`. Internal HTTP endpoints (poll, ack, commands, stats,
WS) are listed in docs/protocol.md.

## 10. Project structure

```text
kmc/
├── compose.yaml              # one-command start (4 services)
├── executor.ks               # telemetry + command executor (runs in-game)
├── boot.ks                   # auto-start on CPU boot (CORE:BOOTFILENAME)
├── bridge/                   # telnet ↔ core-api
│   ├── Dockerfile
│   ├── telnet_client.py      # minimal telnet (IAC, XTERM, NAWS)
│   ├── parser.py             # escape stripping + sentinel framing + ACK/NAK
│   ├── bridge.py             # main service (telemetry fwd + command poll/type)
│   └── tests/                # test_parser.py (25), test_chaos.py, samples/
├── core-api/                 # FastAPI backend
│   ├── Dockerfile
│   ├── main.py               # REST + WebSocket + dispatcher task + chaos flags
│   ├── db.py                 # Postgres access (telemetry + outbox + meta)
│   ├── dispatcher.py         # outbox state machine (store-duck-typed)
│   ├── session.py            # session-break detection (boot change + rewind)
│   ├── test_dispatcher.py    # state-machine tests (fake store)
│   ├── test_session.py       # session-break tests
│   └── schema.sql            # telemetry + commands + meta tables
├── web/                      # dashboard
│   ├── Dockerfile
│   ├── server.py             # static + /api proxy (stdlib)
│   ├── index.html
│   ├── app.js                # WebSocket client + commands + outbox
│   ├── dashboard.js          # canvas plots + navball + profiles
│   └── style.css
├── scripts/                  # host-side tools
│   ├── demo-queue-offline.sh # E2 automation (safe variant)
│   ├── demo-chaos-ack.sh     # E3 automation (safe variant)
│   ├── telnet-probe.py       # standalone validation probe
│   └── dev/                  # ad-hoc dev/debug scripts from the build sessions
└── docs/
    ├── architecture.md       # runtime view: services, paths, telnet, ports
    ├── protocol.md           # wire protocol + real example session
    ├── demo.md               # experiments E1–E6 with real captures
    ├── demo-script.md        # recorded-demo procedure (PLAN 5.6)
    ├── validation.md         # in-game checklist + results
    └── media/                # demo video + 9 captioned screenshots
```

## 11. Images and registry

| Image | Build context | Base image | Notes |
|---|---|---|---|
| `ghcr.io/manigillier/kmc-bridge:0.2.0` | `./bridge` | `python:3.13-slim` | stdlib only |
| `ghcr.io/manigillier/kmc-core-api:0.2.0` | `./core-api` | `python:3.13-slim` | deps pinned in `requirements.txt` (fastapi 0.115.6, psycopg 3.2.3, …) |
| `ghcr.io/manigillier/kmc-web:0.2.0` | `./web` | `python:3.13-slim` | stdlib only |
| `postgres:16-alpine` | — | official | pinned major.minor |

- **No `latest` anywhere**; every image is version-pinned, and
  `compose.yaml` keeps `image:` next to `build:` (PVL practical hint).
- **Registry: GitHub Container Registry (GHCR)** — images are pushed to
  `ghcr.io/manigillier/` and referenced by `image:` in `compose.yaml`.
  Publish (requires `docker login ghcr.io` with a GitHub PAT scoped
  `write:packages`):

  ```bash
  docker compose build
  docker push ghcr.io/manigillier/kmc-bridge:0.2.0    # + kmc-core-api, kmc-web
  ```

  The GHCR packages must be set to **public** (GitHub package settings →
  change visibility) so that anyone can pull them anonymously.
- **Run on a machine that cannot build** (PVL practical hint):

  ```bash
  docker compose pull
  docker compose up --no-build
  ```

  **Verified 2026-12-21** (PVL « check from scratch »): fresh clone of the
  public repo → `docker compose pull` (anonymous GHCR, local images deleted
  first) → `up --no-build` → all 4 services up, `GET /api/health` returns
  `version: 0.2.0`, dashboard served. The LFS video also downloads correctly
  on a fresh clone.

## 12. Troubleshooting

- **Game not detected / "waiting for vessel"**: telnet not enabled in
  kOS; "Simulate in Background" off; wrong `KOS_HOST` (Docker Desktop:
  `host.docker.internal`; Linux: add `extra_hosts:
  host.docker.internal:host-gateway`); wrong `CPU_INDEX` (the attach
  menu shows `<NONE>` or another vessel's CPU); executor not running
  (boot file not set, or a script error on the kOS terminal — read it).
- **Telemetry stops after power-cycling a CPU**: restart the bridge
  (`docker compose restart bridge`) if telemetry does not resume on its
  own (known limitation, validation.md §5).
- **Garbled lines / dropped frames**: the parser strips XTERM escapes
  and searches for `<<< >>>` sentinels; check `docker compose logs
  bridge` — unparsed stream lines are logged as `noise:`. Long lines
  wrap at the terminal width; the parser treats CSI sequences as line
  separators.
- **Typed input seems lost when probing by hand**: raw sockets can read
  the kOS screen but typed input silently vanishes — always use
  `bridge/telnet_client.py` (or `scripts/telnet-probe.py`), which handles
  IAC negotiation.
- **Executor not ACKing**: script errored (read the kOS terminal); IPU
  (instructions-per-update) exceeded — kOS prints a warning; or the
  order line was typed into the wrong CPU's terminal.
- **Port conflicts** (8080 / 8000 already used): change the published
  ports in `compose.yaml`.
- **Stale dashboard after a redeploy**: hard-refresh once
  (Ctrl+Shift+R) — the web server now sends `Cache-Control: no-cache`,
  but an old cached `app.js` can persist one last time.
- **Time warp**: keep warp low while commanding — the executor reads
  terminal input each frame and prints telemetry at up to ~5 Hz; high warp
  starves both.
- **ACKs timing out repeatedly**: raise `ACK_TIMEOUT` (core-api env,
  default 5 s) on a slow machine.

## 13. Guarantees and limitations

Honest list — these read as engineering boundaries, not weaknesses:

- **3–5 Hz telemetry with jitter** (5 Hz gate, ~3.3 Hz effective measured 2026-12-21); fast events (e.g. a staging) can fall
  between two samples. Command round-trip is typically < 1 s but is not
  hard real-time (typing ~10 ms/char + per-frame buffer drain + ACK
  timeout granularity).
- **Gravity-turn-class guidance only** — not precision aerodynamic
  maneuvering.
- **Single vessel / single CPU** at a time (`CPU_INDEX` selects one).
- **Loopback-only telnet, no authentication** — the whole system is
  trusted-local; do not expose port 5410.
- **No stock SAS integration**; steering is kOS `LOCK STEERING` only.
- **Time-warp restrictions** while commanding (see Troubleshooting).
- **Dedup list is 32 entries, in-memory, per executor run**: a
  redelivery of an id evicted from the list (more than 32 event commands
  ago) would re-execute. Redeliveries happen within seconds in practice,
  so the risk is theoretical — stated for completeness.
- **Boot-id residual edge**: a game-clock rewind smaller than the 2 s
  tolerance combined with the same rounded UT can collide undetected
  (validation.md §5); a random/finer boot-id component would close it
  (§16).
- **Descent profile** starts at atmosphere entry (70 km); sub-70 km hops
  show an ascent-only profile.
- **ABORT powers the kOS computer off** (by design): telemetry stops
  until the CPU is rebooted.
- **Chaos flags are in-memory** in core-api and reset to off on restart
  (safe default).

## 14. Design decisions

- **Telnet instead of kRPC.** kRPC would be easier and more reliable —
  precisely why it would defeat the exercise. The course pattern
  (outbox + retry + idempotent consumer) is only meaningful over a
  channel that can actually lose ACKs; kOS's native telnet is that
  channel, with zero extra mods.
- **`LOCK STEERING` instead of stock SAS.** Every guidance action must
  flow through the demonstrated command path; SAS state would bypass
  the outbox entirely.
- **Outbox + executor-side dedup.** Exactly-once effects without
  distributed transactions: the dedup list lives where the effect
  happens, so a redelivery is recognized at the last possible moment.
- **Event vs. state command classes.** Events (STAGE/ABORT) are deduped
  by id; state (GUIDE/THROTTLE) is idempotent by nature — re-applying a
  lock is harmless, so state commands need no dedup list.
- **Single executor per vessel** (telemetry + commands on one CPU): one
  boot id, one session, simple reset semantics; the main loop
  interleaves the telemetry print and input draining every frame
  (effective ~3.3 Hz measured 2026-12-21, print is VM-bound).
  A two-CPU split (dedicated telemetry CPU + command CPU) is
  listed in §16.
- **Pitch unclamped** (authorized deviation from PLAN 4.3's [-10, 90]
  clamp, user request 2026-12-20, executor v0.8.3+): full manual
  control. Heading [0, 360] and roll [-180, 180] clamps remain, matching
  the dial ranges.
- **Telnet-primary channel; no file fallback (yet).** The PLAN §10
  LOG-file fallback channel (executor writes telemetry to a volume file,
  a host collector reads it) is deferred: telnet proved reliable enough
  in testing. Listed in §16.
- **Boot id = rounded game UT + rewind detection** instead of a random
  id: human-readable in logs; the residual collision edge is documented
  (§13) and a random component is a listed extension (§16).

## 15. How AI was used

Most of the code, configuration, and documentation was written by an AI
assistant (Mistral Vibe). The human chose the topic and architecture,
made the design decisions, ran and tested every part in-game, and
reviewed the code. See [docs/validation.md](docs/validation.md) for the
human in-game verification record. Commits carry an AI co-author
trailer.

## 16. Possible extensions

- **Phase 3 — the grail (stretch, not reached):** draw a pitch curve in
  the UI; a server-side guidance law reads the latest telemetry (~3–5 Hz) and
  enqueues `GUIDE <id> HEADING <azimuth> <pitch>` (state class, ABORT
  always overrides). Advanced option: compile the curve into a *single*
  Kerboscript lock expression uploaded once — e.g.
  `LOCK STEERING TO HEADING(90, 90 - SHIP:ALTITUDE/1000).` — and let kOS
  re-evaluate it at physics rate (constraints to verify: typed line
  length, IPU).
- **Multi-vessel support:** per-vessel CPU selection and sessions keyed
  by boot id.
- **LOG-file channel (PLAN §10 fallback):** executor writes telemetry to
  a file on the vessel volume; a host-side collector reads it — removes
  terminal-stream parsing fragility entirely.
- **Grafana / Prometheus** metrics over the Postgres telemetry time
  series.
- **Two-CPU split:** one CPU running telemetry H24, one running the
  command executor.
- **Random/finer boot-id component** to close the rewind-collision
  residual edge (§13).

## 17. Authors & licence

- **Authors:** Mani Gillier (GitHub: [ManiGillier](https://github.com/ManiGillier)).
- **KMC code:** MIT.
- **Third-party components:** kOS v1.6.0.1 — **GPLv3**
  (KSP-KOS/KOS `LICENSE.md`), used as a mod dependency, **not
  redistributed**; KSP 1.12.5 — proprietary, **not redistributed**;
  FastAPI (MIT), PostgreSQL (PostgreSQL License), Python (PSF-2.0),
  Docker (Apache-2.0). No KSLib or other kOS libraries are used.

## Appendix A — Dashboard & telemetry reference

### Command panel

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

### Telemetry fields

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

## Appendix B — Roadmap

- [x] **Milestone 1:** Telemetry dashboard (gauges, plots, orbit diagram,
      navball/artificial horizon, boot script auto-start, reset on boot)
- [x] **Milestone 2:** Durable outbox + idempotent command delivery
      (STAGE/ABORT/GUIDE/THROTTLE via `TERMINAL:INPUT`) — validated
      end-to-end with the real game, including ACK-loss → redelivery →
      executor dedup (`ACK DUP`)
- [x] **Milestone 3:** Chaos mode (drop ACKs, kill bridge) + recorded demo
      — chaos panel implemented, unit-tested and demonstrated live
      (E3 captures in docs/demo.md); demo video recorded
      ([docs/media/demo.mp4](docs/media/demo.mp4)); 9 captioned
      screenshots extracted from the video ([docs/media/](docs/media/),
      extractor: `scripts/dev/extract_frames.py`); recorded-demo
      procedure: [docs/demo-script.md](docs/demo-script.md))
- [x] **Milestone 4:** Manual guidance polish (heading/pitch/roll dials,
      target-vs-actual attitude, navball markers, ascent/orbital
      profiles) — implemented and validated in flight (guidance dials,
      prograde circularization, descent flown 2026-12-20/21; docs/demo.md
      E5 + captioned frames in docs/media/)
- [ ] **Milestone 5 (stretch):** server-side guidance along a UI-drawn
      curve (the ascent-curve *visualization* part is done — see
      Appendix A; the *server-side guidance* part is phase 3, §16)
