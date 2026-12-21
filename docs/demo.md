# KMC — Demonstration experiments

Numbered, reproducible demo experiments (PLAN 5.6 + 8b.2 item 7).
Each experiment lists goal, steps, expected output and a time estimate.
**Every quoted output is a real capture** (date and source given);
anything not yet captured live is explicitly marked *capture pending* —
no output is invented.

Tested with **KSP 1.12.5 (build 03190) + kOS v1.6.0.1**, 2026-12-20.
Stack: `docker compose up --build`, dashboard on http://localhost:8080.

Automations: `scripts/demo-queue-offline.sh` (E2), `scripts/demo-chaos-ack.sh`
(E3). The full recorded-demo procedure (with the plan's STAGE+ABORT
variant) is in [demo-script.md](demo-script.md).

---

## E1 — Live telemetry (2 min)

**Goal.** Show the telemetry path: vessel → kOS terminal → bridge →
core-api → Postgres → WebSocket → dashboard.

**Steps.**
1. Start the stack: `docker compose up --build`.
2. Start KSP, load a vessel with a kOS CPU, boot the executor
   (boot.ks runs it automatically if set as boot file).
3. Open http://localhost:8080.

**Expected.** Connection LED green within ~5 s; PFD fills in at ~3–5 Hz:
altitude/velocity tapes, navball with prograde/retrograde markers,
systems column (apo/peri, delta-v per stage, fuel), strip chart.
`GET /api/stats` shows `game_connected: true` and a growing
`samples_received` counter.

**Real capture** (telemetry frame stored in Postgres, 2026-12-20
21:09:24 UTC, vessel LANDED — full frame in
[protocol.md](protocol.md#example-session-real-captures)):

```json
<<< {"q": 0.0002, "ut": 4789584.6, "met": 41.7, "boot": 4789543.0,
     "status": "LANDED", "alt_asl": 1537.5, "alt_agl": 1.0,
     "vel_surface": 6.0, "vel_orbit": 173.9, "pitch": 59.9,
     "roll": -171.2, "heading": 61.7, "stage": 0, "throttle": 0.0,
     "steering": "NONE", "dv_stage": 0.0, "dv_total": 0.0, ... } >>>
```

Status: **verified live** (many flights). Captioned screenshot:
[media/pfd-liftoff.png](media/pfd-liftoff.png) (video frame at 00:18).

## E2 — Offline queueing: commands flush on game start (5 min)

**Goal.** Show the durable outbox: commands enqueued while the game is
closed sit in Postgres as PENDING and flush in order when the link
returns. Nothing is lost, nothing is sent twice.

**Steps.**
1. Stack running, **game closed**.
2. Run `./scripts/demo-queue-offline.sh` (safe variant: enqueues
   `THROTTLE 0` + `GUIDE KILL`), or enqueue `STAGE` + `ABORT` from the
   UI as in PLAN 5.6 step 1 (only on the pad, with abort actions
   configured).
3. Watch the outbox view: rows stay `PENDING`.
4. Start KSP, load the vessel, boot the executor.

**Expected.** The script prints the PENDING rows, waits for the link,
then shows both rows flip to `ACKED` with `attempts: 1`, in order.
Dashboard telemetry goes live at the same moment.

**Real capture — live automated run** (2026-12-20 21:20 UTC, caught by
the `scripts/dev/e2-watcher.sh` background watcher). Honest note: the
link-down window was caused by an in-UI **ABORT** (which powers the kOS
computer off by design) followed by a **flight revert**, not by a full
KSP quit — the queueing mechanism demonstrated is identical (the
dispatcher only sends while the link is up). Script output:

```text
21:20:05  link DOWN confirmed — launching E2 demo
--- Enqueueing 2 commands while the game is closed...
    THROTTLE 0  -> cmd 446572f0
    GUIDE KILL  -> cmd 3497d8e5
--- Outbox status:
    3497d8e5 GUIDE    -> PENDING (attempts: 0)
    446572f0 THROTTLE -> PENDING (attempts: 0)
    game link UP after ~40s — watching the flush:
    3497d8e5:ACKED:1;446572f0:ACKED:1
=== Demo done: both commands ACKed exactly once, in order. ===
```

Same run, core-api log — including a **bonus live validation**: the
flight revert triggered the boot-id-collision rewind detector for the
first time in production (unit-tested before, seen live now):

```text
21:20:05.553  Enqueued THROTTLE 446572f0 (state)
21:20:05.608  Enqueued GUIDE 3497d8e5 (state)
21:20:47.330  Game clock rewind with unchanged boot id 4788026
              (ut 4788263.2 -> 4788029.1) — revert/save load with
              boot-id collision. Cleared 199 samples.
21:20:47.802  Dispatching THROTTLE 446572f0 (attempt 1)
21:20:48.635  ACK 446572f0
21:20:48.809  Dispatching GUIDE 3497d8e5 (attempt 1)
21:20:49.658  ACK 3497d8e5
```

DB row timestamps confirm the ordered flush (THROTTLE enqueued first,
ACKed first): `446572f0 created 21:20:06, acked 21:20:49` ;
`3497d8e5 created 21:20:06, acked 21:20:50`, both `attempts=1`.

Status: **verified live** (capture above). A literal full-game-quit
run of PLAN 5.6 steps 1–2 remains optional.

## E3 — Drop-ACK → redelivery → executor dedup → exactly one effect (3 min) ★ centerpiece

**Goal.** Show at-least-once delivery + idempotent consumer producing
exactly-once *effects* over the unreliable terminal channel.

**Steps.**
1. Game running, executor booted, **not mid-burn**.
2. Run `./scripts/demo-chaos-ack.sh` (safe variant: sends `THROTTLE 0`,
   a **state** verb), or arm **Drop next ACK** in the UI chaos panel and
   press `STAGE` (PLAN 5.6 step 3, pad only, **event** verb), or
   `VERB=STAGE ./scripts/demo-chaos-ack.sh`.
3. Watch the outbox row and the counters.

**Expected.** Row goes `SENT` (attempt 1) → the ACK is swallowed →
after the 5 s ACK timeout the dispatcher redelivers (attempt 2,
backoff) → row `ACKED`. What happens next depends on the verb class
(executor.ks):

- **Event verb (STAGE/ABORT)** — the centerpiece: the executor
  recognizes the cmdId in its dedup list, answers `ACK <id> DUP` and
  does **not** re-execute → exactly one effect **via dedup**.
  Counters: `redeliveries +1`, `deduped_at_executor +1`.
- **State verb (THROTTLE/GUIDE)** — naturally idempotent, **no dedup**:
  the redelivery re-applies the same lock and gets a plain `ACK` →
  exactly one effect **via idempotence**. Counters: `redeliveries +1`,
  `deduped_at_executor` unchanged. (With `THROTTLE 0` the throttle is
  set to 0 twice — same result.)

**Real capture — live chaos-flag run, EVENT verb (the centerpiece)**
(2026-12-20 21:36 UTC, fresh rocket on the pad, `VERB=STAGE
./scripts/demo-chaos-ack.sh`; stage counter was 7 before):

```text
--- Counters before:  sent=61 acked=56 redeliveries=5 deduped=0
--- Chaos armed: drop_next_ack=true
--- Sent STAGE as cmd aaf73cb3:
    t+1s  SENT attempts=1
    t+5s  PENDING attempts=1      ← ACK swallowed, ACK-timeout retry
    t+6s  ACKED attempts=2        ← redelivered, executor answers DUP
--- Counters after:  sent=63 acked=57 redeliveries=6 deduped=1
```

Service logs of the same run:

```text
21:36:39.367  bridge: Typing order: 'STAGE aaf73cb3' (attempt 1)
21:36:39.904  bridge: CHAOS: swallowed ACK aaf73cb3 — row stays SENT for redelivery/dedup
21:36:44.260  core-api.dispatcher: ACK timeout for aaf73cb3 (attempts=1) — back to PENDING
21:36:45.712  bridge: Typing order: 'STAGE aaf73cb3' (attempt 2)
21:36:46.102  bridge: ACK: aaf73cb3 DUP
21:36:46.105  core-api.dispatcher: ACK aaf73cb3 (DUP — executor deduped the redelivery)
```

**In-game proof of exactly-one effect:** the stage counter went
**7 → 6** (one staging), not 7 → 5 — the redelivered `STAGE` was
recognized in the executor's dedup list and not re-executed. The
rocket stayed on the pad (throttle 0, thrust 0 — the player controls
throttle-up).

**Real capture — live chaos-flag run, STATE verb** (2026-12-20 21:19
UTC, vessel coasting, `THROTTLE 0` variant):

```text
--- Counters before:  sent=0 acked=0 redeliveries=0 deduped=0
--- Chaos armed: drop_next_ack=true
--- Sent THROTTLE as cmd 0fb81750:
    t+1s  SENT attempts=1
    t+5s  PENDING attempts=1      ← ACK swallowed, ACK-timeout retry
    t+6s  ACKED attempts=2        ← redelivered, plain ACK (state verb)
--- Counters after:  sent=2 acked=1 redeliveries=1 deduped=0
```

Same run, service logs (the bridge swallows the ACK — chaos flags ride
in the poll responses):

```text
21:19:01.629  bridge: Typing order: 'THROTTLE 0fb81750 0' (attempt 1)
21:19:02.274  bridge: CHAOS: swallowed ACK 0fb81750 — row stays SENT for redelivery/dedup
21:19:02.527  bridge: CHAOS: cleared drop_next_ack server-side (consumed)
21:19:07.532  bridge: Typing order: 'THROTTLE 0fb81750 0' (attempt 2)
21:19:08.326  bridge: ACK: 0fb81750
21:19:07.475  core-api.dispatcher: Dispatching THROTTLE 0fb81750 (attempt 2)
21:19:08.332  core-api.dispatcher: ACK 0fb81750
```

**Real capture — dedup path** (event verb, milestone-2 validation
— validation.md §4.2/§4.3, 2026-12-20):

```text
ABORT aa00000a          →  ACK aa00000a
ABORT aa00000a (again)  →  ACK aa00000a DUP     ← not re-executed
Simulated ACK loss (row reset to PENDING) → PASS — redelivery typed,
executor returned `ACK <id> DUP`, deduped_at_executor=1, row ACKED
— exactly one effect across two deliveries
```

Status: **fully verified live** — state-verb redelivery (21:19 capture
above) and event-verb `ACK DUP` under the live chaos flag (21:36
capture above, with in-game exactly-one-staging proof). Video frames:
[media/chaos-ack-loss-retry.png](media/chaos-ack-loss-retry.png)
(01:34, 50% ACK drop + retry ladder) and
[media/superseded.png](media/superseded.png) (02:07, the latest-wins
fix demonstrated live).

## E4 — Link loss and recovery (3 min)

**Goal.** Show reconnect backoff, the telemetry gap, and outbox
recovery (PLAN 5.6 steps 4–5).

**Steps.**
1. Game running, telemetry live.
2. `docker compose stop bridge` → dashboard LED goes red, strip chart
   flatlines (telemetry gap), bridge polls stop.
3. `docker compose start bridge` → the bridge re-attaches (backoff
   1–30 s visible in `docker compose logs bridge`), telemetry resumes;
   any row stuck in `SENT` returns to `PENDING` and is redelivered.
4. Variant: quit the game → `game_connected: false`, UI shows the
   vessel offline, reconnect backoff in the bridge log.

**Expected.** No data loss: samples resume on the same session (same
`boot` id); a new executor start (new `boot` id) triggers a clean
reset instead of mixing histories.

**Real capture** (live run, 2026-12-20 21:16–21:17 UTC, vessel in
powered ascent — the game and the kOS CPU were never affected, only the
dashboard's telemetry feed):

```text
21:16:55  last sample before stop: met 59.2, alt 10 129 m
21:16:56  docker compose stop bridge
21:17:10  GET /api/stats -> bridge_alive: false   (stale threshold = 10 s)
          latest sample still frozen at met 59.2 (received 21:16:55)
21:17:14  docker compose start bridge
21:17:23  bridge log: "Attached. Watching telemetry stream"
21:17:35  telemetry resumed: met 98.9, alt 43 788 m, vel_vert 900.7 m/s
          -> ~40 s gap, SAME session (met continuous 59.2 -> 98.9,
             no reset, history preserved)
```

Observed during this run (fixed same day): `game_connected` is only
refreshed by bridge polls, so it kept its last value (`true`) while the
bridge was down — the footer could show « vessel link UP » next to
« bridge DOWN ». `web/app.js` now shows the vessel link as DOWN whenever
the bridge is not alive (state unknown without polls). The dispatcher
itself was never at risk: `tick()` checks `bridge_alive()` first and
recovers SENT rows to PENDING on bridge loss.

Status: **verified live** (capture above).

## E5 — Manual guidance from the UI, phase 2 (5 min)

**Goal.** State-class commands through the same outbox: hold a
heading/pitch, hold prograde, set throttle — each visible as an
`ACKED` row with its ACK round-trip in the console.

**Steps.**
1. Game running (pad is fine for most of it).
2. Set the heading dial to 90 (east) and pitch dial to 80 → auto-sends
   `GUIDE <id> HEADING 90 80` 400 ms after the last change.
3. Press PROGRADE (NAV mode ORBIT) → `GUIDE <id> PROGRADE`; switch NAV
   to SURFACE → `SURFPROGRADE` (KSP-SAS-style surface frame).
4. Move the throttle slider → `THROTTLE <id> <v>`.
5. Press KILL → `UNLOCK STEERING`, steering readout `NONE`.

**Expected.** Each action appears in the outbox as `ACKED`; the FMA
strip shows the active steering mode; the navball heading bug and the
prograde/retrograde markers track the selected frame; the dials
initialize from the executor's commanded/actual state on reload.

**Real capture — in-flight guidance session** (2026-12-20 21:42–22:00
UTC, 1 Hz monitor log + outbox DB; executor v0.8.x). 39 commands in the
window (23 GUIDE, 7 STAGE, 9 THROTTLE), all reaching ACKED. Round-trips:
STAGE avg 0.95 s (max 1.32 s), GUIDE avg 1.92 s (max 8.0 s — ACK-loss
retries), THROTTLE avg 2.74 s (max 8.2 s — includes the stale-redelivery
incident of validation.md §6.1, fixed since).

**Target-vs-actual tracking, verified in flight** (monitor log quotes):

```text
21:43:13  steer=HEADING cmd=0.0/79.0/0.0  pitch=87.9  head=59.3   ← slewing toward the commanded attitude
21:45:39  steer=HEADING cmd=1.0/0.0/0.0   pitch=0.1   head=359.8  ← CONVERGED at 60 km, vs=1351 m/s
21:48:08  steer=HEADING cmd=0.0/0.0/0.0   pitch=0     head=0      ← ORBITING at 98 km
21:48:35  steer=RETROGRADE                (retrograde hold exercised at high altitude)
```

Steering modes exercised during the session: HEADING hold, RETROGRADE
hold, NONE/KILL. The one real bug found in this session (stale state
redelivery overwriting a newer ACKed command) is recorded and fixed in
[validation.md](validation.md) §6.1.

Status: **verified in flight** (capture above). PFD screenshots
extracted from the demo video — see
[media/README.md](media/README.md) (e.g. `pfd-liftoff.png`,
`circularization-prograde.png` for the 100 km profile swap,
`descent-profile-parachutes.png` for the descent view).

## E6 — UI-drawn flight path, server-side guidance (phase 3, stretch)

**Status: not reached.** Documented as an extension (README section
16): draw a pitch curve in the UI, server-side guidance law enqueues
`GUIDE HEADING` once per second, or compile the curve into a single
Kerboscript lock expression uploaded once, e.g.
`LOCK STEERING TO HEADING(90, 90 - SHIP:ALTITUDE/1000).`

---

## Recording the demo

The full recording procedure (screen capture, shot list, the plan's
STAGE+ABORT variant on the pad) is in [demo-script.md](demo-script.md).
**Done (2026-12-21):** [`media/demo.mp4`](media/demo.mp4) — a flight
with takeoff, chaos test, live game view and landing (~34 MB).
**Screenshots done (2026-12-21):** 9 captioned frames extracted
from `demo.mp4` at the pilot's timestamps — caption table in
[media/README.md](media/README.md).
