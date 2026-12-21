# KMC — Architecture

Companion to the README. Describes the runtime view: services, the two
data paths (telemetry up, commands down), the telnet link to the game,
and session management. For the wire format see [protocol.md](protocol.md);
for what was verified in-game see [validation.md](validation.md).

## 1. Context and constraints

- **The game runs outside Docker.** KSP 1.12.5 + kOS v1.6.0.1 run on the
  host (Windows). The kOS telnet server listens on `127.0.0.1:5410`.
  From inside the containers it is reached as `host.docker.internal:5410`
  (Docker Desktop provides this hostname; on Linux add
  `extra_hosts: host.docker.internal:host-gateway`).
- **The kOS telnet server is a human terminal, not an API.** It emits
  VT100/XTERM escape sequences, attach menus and echo; input is accepted
  as typed keystrokes. There is no request/response RPC — hence the
  sentinel framing and the typed-order protocol (see protocol.md).
- **No kRPC, no stock SAS.** kRPC would be an easier telemetry source but
  is a different mod dependency the plan excludes; guidance is computed
  in kOS (`LOCK STEERING`) rather than by the stock SAS so that the
  command path stays inside the pattern-A mechanism being demonstrated.

## 2. Context diagram

```
+--------------------------- HOST (Windows) ---------------------------+
|                                                                      |
|   KSP 1.12.5 + kOS v1.6.0.1                                          |
|   +-------------------+      telnet 127.0.0.1:5410                   |
|   | kOS CPU (vessel)  | <---------------------------+                |
|   | executor.ks       |   terminal stream (VT100)   |                |
|   | boot.ks (archive) |                             |                |
|   +-------------------+                             |                |
|                                                     |                |
|   Docker Desktop (compose.yaml, 4 containers)       |                |
|   +-------------+   +--------------+   +---------+  |                |
|   | web :8080   |   | core-api     |   | bridge  |  |                |
|   | static +    |   | FastAPI      |   | telnet  |──+                |
|   | /api proxy  |──>| :8000        |   | client  |                   |
|   +-------------+   |              |   +---------+                   |
|          |          |  dispatcher  |                                 |
|          | WS       |  outbox      |                                 |
|          v          +------+-------+                                 |
|   +------------+           |                                         |
|   | Browser    |           | SQL                                     |
|   | dashboard  |           v                                         |
|   +------------+     +------------+                                  |
|                      | Postgres |                                  |
|                      | :5432    |                                  |
|                      +------------+                                  |
+----------------------------------------------------------------------+
```

## 3. Services

| Service | Image | Role |
|---|---|---|
| `web` | `ghcr.io/manigillier/kmc-web:0.2.0` (python:3.13-slim) | Serves the static dashboard and proxies `/api/*` and `/ws/*` to core-api, so the browser has a single origin (`:8080`). Python stdlib only. |
| `core-api` | `ghcr.io/manigillier/kmc-core-api:0.2.0` (python:3.13-slim) | FastAPI. Telemetry ingestion, session-break detection, command outbox (Postgres), dispatcher state machine, chaos flags, WebSocket broadcast. |
| `bridge` | `ghcr.io/manigillier/kmc-bridge:0.2.0` (python:3.13-slim) | Owns the telnet connection to kOS. Parses telemetry frames out of the terminal stream, types order lines into the terminal, reports ACK/NAK. Stdlib only (own minimal telnet client — Python 3.13 removed `telnetlib`). |
| `db` | `postgres:16-alpine` (pinned) | Durable store: telemetry samples, command outbox rows. |
| game side | `executor.ks`, `boot.ks` | kOS scripts archived in `Ships/Script/`. `boot.ks` (set as the CPU boot file) starts `executor.ks` automatically on CPU boot. |

## 4. Telemetry path (game → browser)

1. `executor.ks` builds a JSON sample 5×/second (kOS `PRINT`, tTelemPeriod = 0.2 s).
2. The line is wrapped in sentinels: `<<< {json} >>>` and appears in the
   telnet terminal stream, mixed with echo, menus and escape sequences.
3. `bridge/parser.py` strips VT100/XTERM escape sequences and extracts
   only sentinel-framed lines; malformed frames are dropped and counted.
4. The bridge `POST`s each sample to `core-api /api/telemetry`.
5. core-api runs `session.detect_session_break()` (boot-id change or
   game-clock rewind). On a break it clears old samples and broadcasts a
   `reset` event; otherwise it stores the sample in Postgres.
6. core-api broadcasts the sample to all WebSocket clients
   (`/ws/telemetry`); the dashboard renders it (PFD, navball, profiles,
   tables). History is available via `GET /api/telemetry/history`.

Freshness: the bridge reports `game_connected` on every poll
(`GET /api/bridge/poll?game_connected=...`); core-api considers the game
link up only while telemetry is younger than `TELEM_FRESHNESS` (5 s).

## 5. Command path (browser → game)

1. The dashboard `POST`s `/api/commands` (verb + args). core-api
   validates, assigns a random 8-hex `short_id`, and inserts an outbox
   row with status `PENDING`. **The row is durable before anything is
   sent** — this is the outbox pattern.
2. The dispatcher (core-api) picks due `PENDING` rows, marks them `SENT`
   (attempt 1, `next_attempt_at = now + ACK_TIMEOUT`), and the bridge
   picks them up on its next poll (`GET /api/bridge/poll` returns due
   `SENT` rows).
3. The bridge types the order line into the kOS terminal, character by
   character (`TYPE_CHAR_DELAY` between keys): `<VERB> <short_id> [args...]`
   + Enter.
4. `executor.ks` reads the line on `TERMINAL:INPUT`, validates it,
   applies the effect (stage / abort / steering lock / throttle lock),
   and prints `ACK <short_id>` (or `ACK <short_id> DUP` if this id was
   already executed, or `NAK <short_id> <reason>`).
5. The bridge parses the ACK/NAK line out of the stream and `POST`s it to
   `/api/bridge/ack`. core-api marks the row `ACKED` (or `FAILED` on
   NAK) and increments `deduped_at_executor` when the ACK was a DUP.
6. If no ACK arrives within `ACK_TIMEOUT` (default 5 s), the dispatcher
   retries with exponential backoff (1 s, 2 s, 4 s, … capped at 30 s,
   max 5 attempts) — **at-least-once delivery**. Because the executor
   dedupes by `short_id`, the *effect* is exactly-once.

The full state machine and the crash scenarios are explained in the
README section "Failure and recovery, explained".

## 6. The telnet link, in detail

- **Attach.** On connect, kOS shows an attach menu listing the vessels'
  CPUs. The bridge sends the selection number (`CPU_INDEX`, default 1)
  and lands on the CPU's terminal. If the wrong CPU is attached, the
  stream shows another vessel's terminal — check `CPU_INDEX`.
- **Negotiation.** `bridge/telnet_client.py` implements just enough of
  RFC 854/857/858/1073/1091: it filters IAC bytes, answers DO/DONT/
  WILL/WONT, identifies as `XTERM`, and reports the terminal size via
  NAWS. Reference: `doc/source/general/telnet.rst` in KSP-KOS/KOS.
  (Plain raw sockets can *read* the screen but typed input silently
  vanishes — always use this client.)
- **Framing.** Telemetry is wrapped in `<<< ... >>>` sentinels because
  the raw stream contains escape sequences, command echo and menu text.
  Order lines are plain typed text terminated by Enter; ACK/NAK lines
  are parsed with a strict regex (`^(ACK|NAK) <id>`).
- **Reconnect.** On connection loss the bridge retries with backoff
  (`RECONNECT_MIN`..`RECONNECT_MAX`, 1..30 s) and re-attaches. core-api
  detects bridge loss via the missing poll heartbeat (`bridge_stale`,
  10 s) and stops dispatching until the bridge returns.

## 7. Session management

A *flight session* starts each time `executor.ks` starts. It is
identified by the `boot` field (game UT at executor start, rounded).

- **Boot-id change** (CPU reboot, new vessel, new flight): obvious new
  session → old telemetry cleared, dashboard reset broadcast.
- **Boot-id collision** (revert flight / load save): the game clock
  rewinds, so a new executor can round to the *same* boot id. The
  giveaway is `ut` decreasing while the boot id stays the same —
  `detect_session_break()` catches this (threshold: a rewind larger
  than a few seconds; see `core-api/session.py`).
- Known residual edge: a revert that lands on the *exact same* UT and
  boot id with a monotonically increasing clock is not detectable from
  telemetry alone (documented in README "Guarantees and limitations").

## 8. Ports

| Port | Bind | Used by |
|---|---|---|
| 8080 | host | `web` — dashboard + `/api` proxy (the only port the browser needs) |
| 8000 | host | `core-api` — direct API access / debugging |
| 5432 | **internal Docker network only** | `db` — Postgres (not published; inspect with `docker compose exec db psql -U postgres -d kmc`) |
| 5410 | host loopback | kOS telnet server (game side; reached from containers via `host.docker.internal`) |

## 9. Deployment notes

- Game-side scripts live in the repo root (`executor.ks`, `boot.ks`) and
  are **copied by hand** into
  `C:\SteamLibrary\steamapps\common\Kerbal Space Program\Ships\Script\`.
  Changes activate on the next CPU boot (boot.ks runs the executor
  automatically). Never reboot the CPU mid-flight just to deploy.
- `boot.ks` must be set as the kOS CPU's boot filename
  (`SET BOOTFILE` … or via the kOS UI) so the executor starts with the
  CPU.
- Container images are pinned (`ghcr.io/manigillier/kmc-*:0.2.0`, `postgres:16-alpine`,
  `python:3.13-slim`); `compose.yaml` has `image:` next to `build:`.
  Images are pushed to **GitHub Container Registry** (`ghcr.io/manigillier/`)
  — see README §11 for push/pull commands and the run-without-build flow.
- After recreating `core-api`, restart `bridge` too
  (`docker compose restart bridge`): the bridge resolves core-api's DNS
  name at connect time and can hold a stale address.
