# In-game validation record

All results below were produced on the author's PC with **KSP 1 +
kOS v1.6.0.1** (vessel `test`, CPU tag `CX-4181`, telnet on
`127.0.0.1:5410`). Commands were driven over telnet by the helper
scripts in `scripts/`; the human operated the game (launch, reboot,
scene changes) and confirmed physical effects on screen.

## 1. Telnet transport

| Check | Result |
|---|---|
| Connect + attach menu navigation | PASS — send CPU number + CR after the menu `>` prompt; typing early yields "Garbled selection" |
| IAC negotiation | PASS — answer/filter DO/DONT/WILL/WONT; dedup repeated pairs (kOS re-sends IAC WILL ECHO) |
| Idle detach | kOS detaches idle clients after ~12 s; fixed by IAC NOP (`FF F1`) keepalive every 5 s |
| Break a running script remotely | PASS — IAC IP (`FF F4`, telnet Interrupt Process = Ctrl-C) prints `Program aborted.` and returns to the interpreter; also flushes typed-ahead input |
| Clone mode | Multiple clients per CPU share screen/keyboard — avoid probing while the bridge is attached |
| CR-only input | kOS Return key is `0x0D` only (CR+LF garbles menu input) |

## 2. Executor telemetry (milestone 1)

| Check | Result |
|---|---|
| Telemetry frames `<<< {json} >>>` at ~1 Hz (executor v0.8.x) | PASS — parsed cleanly out of the XTERM stream (cursor moves, mid-JSON wraps) |
| Executor v0.9.0: 5 Hz gate (`tTelemPeriod = 0.2`) + input buffer drained each frame | VERIFIED in flight 2026-12-21 (session 00:32–00:38 UTC, 1134 samples; archive copy 22:00 UTC 2026-12-20 predates the flight, previous gate was 1.0 s). Effective telemetry **~3.3 Hz** (median interval 303 ms, mean 342 ms, 44 gaps > 500 ms, max 1.76 s) — the bottleneck is `printTelemetry()` itself (~0.3 s of kOS VM time per print), not the period gate. Commands: **23/23 ACKed, none lost** (15 GUIDE, 5 STAGE, 3 THROTTLE) |
| All schema fields | PASS — see README field table; `SHIP:SENSORS:ACC` absent without an accelerometer part, so G-force is computed from thrust/mass |
| Attitude (pitch/heading/roll from `SHIP:FACING` + vector math) | PASS — pad state verified: `pitch=90, heading=0, roll=0`; navball renders live |
| Delta-v per stage | PASS — `SHIP:DELTAV:CURRENT`, `STAGE:DELTAV:CURRENT`, `SHIP:DELTAV:VACUUM` |
| Real flights | PASS — reached SUB_ORBITAL at 126.8 km, then ORBITING; 889+ samples stored |

Kerboscript pitfalls found and fixed (recorded for future edits):

- Quotes escape by **doubling** (`""`), not backslash.
- Builtin names are reserved (`status`, `apo`, `peri`, `lat`, `lon`,
  `alt`, `q`, `f`, …) — all executor variables use a `t` prefix and
  helper functions avoid builtin names.
- `LOCK`/`SET` inside a function create **global** scope — locks made
  in `handleLine` persist after it returns (verified via docs +
  in-game throttle lock test).
- CPU reboot wipes the vessel volume — `boot.ks` re-copies
  `executor.ks` from the archive on every boot.

## 3. Boot script + reset on start

| Check | Result |
|---|---|
| `boot.ks` on volume + `SET CORE:BOOTFILENAME TO "boot.ks".` | PASS — verified via `PRINT CORE:BOOTFILENAME.` → `boot.ks` |
| Auto-start on CPU reboot | PASS — executor restarted by itself after in-game reboot (new `boot` id in telemetry) |
| Boot id in every frame | PASS — `"boot":<ut at script start>` present in all frames |
| Auto-reset on boot change | PASS — core-api log: `New boot detected (4767551 -> 4767335). Cleared 0 samples.` (0 because a manual reset had just emptied the DB); dashboard receives `{"type":"reset"}` and clears history |
| Manual reset | PASS — `POST /api/telemetry/reset` cleared 4573 samples |
| Reset survives core-api restart | PASS — boot id persisted in Postgres `meta` table |
| Rewind detection live (boot-id collision) | PASS — first production catch 2026-12-20 21:20:47 UTC during a flight revert: core-api log `Game clock rewind with unchanged boot id 4788026 (ut 4788263.2 -> 4788029.1) — revert/save load with boot-id collision. Cleared 199 samples.`; dashboard received the reset broadcast and cleared history (see docs/demo.md E2) |

## 4. Command path (milestone 2)

### 4.1 Kerboscript constructs (parse test `scripts/dev/t_parse.ks`, run in-game)

```
split_len=2  split_0=STAGE  split_1=abc123  upper=STAGE
num_int=90  num_dec=0.5  num_neg=-10  num_bad=-999
dedup_seen=yes  dedup_other=no  after_remove_len=0  substr=abc
PARSE TEST DONE
```

All PASS: `SPLIT` returns a List, `TONUMBER(default)` parses
int/decimal/negative and falls back on error, List `INDEXOF`/`REMOVE`,
`SUBSTRING`, `TOUPPER`. Compile-only checks passed: `STAGE.` inside a
function, `LOCK` inside a function, `ELSE IF` chains.

### 4.2 Command tests (typed via telnet into the running executor v0.2)

| Order line | Expected | Got |
|---|---|---|
| `GUIDE aa000001 KILL` | ACK | `ACK aa000001` PASS |
| `GUIDE aa000002 UP` | ACK | `ACK aa000002` PASS |
| `GUIDE aa000003 HEADING 0 90` | ACK | `ACK aa000003` PASS |
| `GUIDE aa000004 HEADING 0 95` | ACK (pitch clamped 95→90) | `ACK aa000004` PASS |
| `THROTTLE aa000005 0.05` | ACK + throttle lock | `ACK aa000005`; telemetry `throttle` went `0…0, 0.05, 0.05, 0.05, 0…0` PASS |
| `THROTTLE aa000006 0` | ACK | `ACK aa000006` PASS |
| `BOGUS aa000007` | NAK | `NAK aa000007 badverb` PASS |
| `GUIDE aa000008` | NAK | `NAK aa000008 badargs` PASS |
| `THROTTLE aa000009 xyz` | NAK | `NAK aa000009 badnum` PASS |
| `ABORT aa00000a` | ACK | `ACK aa00000a` PASS |
| `ABORT aa00000a` (duplicate) | ACK DUP (dedup) | `ACK aa00000a DUP` PASS |

11/11 PASS. Thrust stayed 0 throughout (no active engine) — pad-safe.

### 4.3 Full stack end-to-end (UI API → outbox → bridge → executor → ACK)

| Scenario | Result |
|---|---|
| Enqueue `GUIDE UP` via `POST /api/commands` | PASS — `Enqueued` → `Dispatching (attempt 1)` → bridge `Typing order: 'GUIDE 4b66a837 UP'` → `ACK: 4b66a837` → row `ACKED` in ~0.9 s |
| Queue 2 commands while bridge stopped | PASS — both stayed `PENDING`, `bridge_alive=False` detected after 10 s stale |
| Restart bridge | PASS — both redelivered (attempt 2), typed **in order**, both `ACKED` |
| Simulated ACK loss (row reset to PENDING) | PASS — redelivery typed, executor returned `ACK <id> DUP`, `deduped_at_executor=1`, row `ACKED` — **exactly one effect across two deliveries** |
| Live chaos `drop_next_ack` + `STAGE` on pad (E3 centerpiece, 2026-12-20 21:36 UTC) | PASS — `Typing order: 'STAGE aaf73cb3' (attempt 1)` → `CHAOS: swallowed ACK` → ACK timeout → `Typing order (attempt 2)` → `ACK: aaf73cb3 DUP` → row `ACKED attempts=2`, `deduped_at_executor` 0→1; **in game: stage 7→6 exactly (one staging across two deliveries)**, rocket stayed on pad (throttle 0). Full capture: docs/demo.md E3 |
| Live chaos `drop_next_ack` + `THROTTLE 0` in flight (state verb, 2026-12-20 21:19 UTC) | PASS — same cycle, plain ACK on redelivery (state verbs idempotent, not deduped), `redeliveries` +1, `deduped` unchanged; flight unaffected (throttle already 0). Full capture: docs/demo.md E3 |
| WS command events | PASS — raw-socket WS client received `enqueued → sent → acked` live (the exact path the dashboard uses) |

### 4.4 Automated tests

| Suite | Result |
|---|---|
| `bridge/tests/test_parser.py` | 25/25 PASS — incl. ACK/NAK parsing, `DUP` flag, ACK glued to noise via cursor moves, ACK split across TCP segments, invalid-id rejection, ACK interleaved between telemetry frames (regression test for an inter-frame swallowing bug found during milestone 2) |
| `core-api/test_dispatcher.py` | 8/8 PASS — PENDING→SENT→ACKED, one-in-flight, ACK timeout → backoff → redelivery, max attempts → FAILED, bridge stale → SENT recovery, game offline → no dispatch + ordered flush, NAK → retry → FAILED, dup ACK counter, unknown ACK/NAK ignored |

### 4.5 Guidance UI batch (executor v0.3 + dashboard dials)

Executor v0.3 additions: `steering` mode tracking (`NONE`/`PROGRADE`/
`RETROGRADE`/`UP`/`KILL`/`HEADING`), `ta` (true anomaly), ship-frame
prograde components `prog_x/y/z`, and `GUIDE <id> HEADING <h> <p> [r]`
with optional roll (`LOCK STEERING TO HEADING(h,p,r)`).

| Check | Result |
|---|---|
| Executor v0.3 in-game: banner, `ACK` for `HEADING 90 45 30` (with roll) and `PROGRADE` | PASS (typed via telnet, `ACK bb000001` / `ACK bb000002`) |
| `steering` field transitions NONE→PROGRADE, `ta` present in telemetry | PASS (observed in live stream) |
| JS syntax (dashboard.js, app.js) | PASS (`new Function` parse) |
| Mock-DOM functional tests (44 assertions) | PASS — dial angle math (hdg/pitch/roll mappings, wraps, clamps), needle angles, debounced auto-send bodies (`GUIDE HEADING h p r`, `THROTTLE v`), steering button highlight, contextual panel switch at 100 km, orbit vessel position at ta=0/90/180 vs peri/apo markers, navball P/R markers incl. rim-clamp alpha and degenerate directly-behind skip |
| `python -m py_compile` (core-api, bridge) | PASS |
| Bridge attach with no CPU on menu (`<NONE>`) | PASS after fix — previously falsely reported "Attached" and hung; now raises, reconnect loop retries with backoff until a vessel CPU appears |
| Live E2E of dial auto-send → ACK → `steering:"HEADING"` | PENDING — vessel splashed (T+183 s) before flight test; bridge is retrying, ready when a ship is loaded |
| Visual check of prograde/retrograde marker positions + roll sign vs stock navball | PENDING — needs in-flight comparison |
| `GUIDE KILL` changed to `UNLOCK STEERING.` (was `LOCK STEERING TO "kill"`) so manual control returns; mode → `NONE` | DEPLOYED to archive (`Ships/Script/executor.ks`), takes effect on next CPU boot — in-game ACK + unlock behavior PENDING |
| `ABORT` now triggers KSP's own abort action group (`ABORT ON.` = in-game Abort button/Backspace), sets throttle lever → 0 (`PILOTMAINTHROTTLE`, persists after power-off), ACKs, then `SHUTDOWN` ~1 s later from the main loop — computer powers off, all locks die with the program | **PASS in-game (2026-12-20, pad, PRELAUNCH)**: typed `ABORT te000001` via telnet → `ACK te000001` → `Program aborted.` → computer powered off (confirmed visually by user). Later the same day the user clicked **ABORT in the dashboard**: `ACK 7c062096` → power off again — full UI→game path validated |
| Live UI command path (2026-12-20, user-driven from dashboard) | **PASS**: throttle slider auto-send (`THROTTLE 0.35`, `0.55` ACKED), dial auto-send with roll (`GUIDE HEADING 90 31 0`, `HEADING 90 4 0` ACKED), `GUIDE RETROGRADE` ACKED, `THROTTLE 0` ACKED |
| Bridge auto-recovery after CPU power-on | **PASS**: with CPU off, attach correctly rejected (`<NONE>` check); auto-attached when CPU appeared — no manual restart needed. v0.4 banner confirmed live in bridge log |
| Offline queue flush across reboot | **PASS**: a GUIDE typed into the dying terminal during ABORT was re-typed (attempt 3) after the executor rebooted and ACKed — at-least-once delivery worked as designed |
| Boot-id collision after save revert | **ISSUE FOUND 2026-12-20, FIXED same day (core-api)**: reverting/loading a save rewinds game UT, so a new executor instance can get the **same** boot id (rounded UT at start) as a previous session → the boot-change auto-reset did not fire and old/new history mixed. Observed twice (145 rows cleared manually the first time; 694 rows the second time — boot 4780510, met rewinding 981.7 -> 43.9). Fix: `session.py` `detect_session_break()` detects game-clock rewinds (ut drop > 2 s) with unchanged boot id and resets; detector initialized from DB at startup. 8 unit tests PASS; live-verified no false positives. See known limitations for the residual edge |
| Refresh breaking plots (zigzag lines) | **FIXED 2026-12-20**: WS sends latest sample on connect, then loadHistory pushed fetched history after it → array `[newest, oldest…newest]`. loadHistory now merges+sorts by (boot, ut) and dedupes; pushSample drops tail duplicates. Regression-tested (deterministic + race scenarios) |
| Control sync on reload / new craft | **IMPLEMENTED 2026-12-20**: first real telemetry sample initializes dials+slider — commanded target (`cmd_h/p/r`, executor v0.5) when steering=HEADING, else actual attitude; WS reset re-arms sync for new craft; user touch wins within a session. 13 mock-DOM assertions PASS. Executor v0.5 deployed to archive; in-game `cmd_*` validation PENDING (activates on next CPU boot — running instance was v0.4, not rebooted mid-flight) |
| Prograde frame modes (KSP-style ORBIT/SURFACE) | **IMPLEMENTED 2026-12-20**: user reported the prograde marker incorrect — executor used `PROGRADE:VECTOR` (orbital frame only) while KSP's navball switches frames. Executor v0.6 adds surface-frame prograde (`surf_x/y/z` from `SHIP:VELOCITY:SURFACE:NORMALIZED`, zero vector at rest); UI gains a NAV: ORBIT/SURFACE toggle (FMA strip, localStorage-persisted) switching both the P/R markers and the velocity tape (VORB/VSUR). 18 mock-DOM assertions PASS (marker positions per frame, tape values/titles, old-executor fallback, zero-vector hide, persistence). v0.6 in archive; in-game visual comparison vs stock navball PENDING (next CPU boot) |
| Ascent profile: altitude vs downrange | **IMPLEMENTED 2026-12-20** (user request): X axis is now horizontal distance — cumulative haversine over lat/lon legs (Kerbin R=600 km) — instead of MET; prediction extends at constant horizontal speed `sqrt(vel_surface² − vel_vert²)`; nice-step distance gridlines; impact marker at predicted downrange. Mock tests: haversine accuracy (1° = 10472 m), pixel-offset/downrange proportionality (ratio 1/3 from distance legs, explicitly ≠ time-based 1/2), vertical-ascent trace at downrange 0, prediction extension + impact label |
| GUIDE PROGRADE/RETROGRADE follow NAV mode | **IMPLEMENTED 2026-12-20** (user confirmed): UI sends `SURFPROGRADE`/`SURFRETROGRADE` in SURFACE mode; executor v0.7 locks `LOOKDIRUP(surfaceVelNorm ±, shipUp)` (re-evaluated per tick → tracks turning velocity; roll ref = current ship up, ship-right fallback if near-parallel; <0.5 m/s holds current attitude). core-api GUIDE_TARGETS extended. Mock tests: target selection per mode for all four guide buttons. In-game lock behavior PENDING (v0.7 activates on next CPU boot) |
| KSP-style navball interior (orthographic) | **IMPLEMENTED 2026-12-20** (user request: "more lines than just horizontal ones, take a look at KSP's"): executor v0.8 emits `axes` (ship right/up/forward, world frame) and `ref` (horizontal north/east/local up) so the UI projects through the exact same axes as the P/R markers — no convention guessing. New interior: orthographic projection with curved horizon (stays visible to 90° pitch — the legacy linear interior lost it above ~50°), curved pitch ladder (solid above/dashed below), and an equator compass rose (ticks every 5°, labels every 30° with N/E/S/W) rotating with the ball. Ground fill = horizon arc + rim arc through the ground side. Legacy linear interior kept as fallback for old executors. ~25 mock assertions PASS: projection math, horizon arc geometry at 0/45/90° pitch, ground fill side (incl. 90° roll), rose tick direction, ortho/legacy path selection |
| Executor v0.8 runtime error: `EAST` undefined | **FIXED 2026-12-20 (v0.8.1)**: kOS v1.6.0.1 has no `EAST` builtin (NORTH and UP exist) — runtime error at first telemetry print, executor aborted. Fix: east = `HEADING(90,0):VECTOR` (documented, horizontal by construction) instead of `EAST:VECTOR`. Verified in-game via telnet: v0.8.1 banner, 5 frames parsed with axes/ref, all 6 vectors unit-length and mutually orthogonal, no errors after banner. **East direction empirically validated**: on the pad at KSC (pitch 90°, vel_surface=0, vel_orbit=175 m/s planetary rotation), orbital prograde at rest is physically eastward and matches the emitted east vector in ship frame exactly ([1,−0.007,−0.001] vs [1.0,−0.007,0.0]) — east is correct, not mirrored, despite KSP's left-handed world frame |
| Orbital view scale wrong (sub-orbital arcs) | **FIXED 2026-12-20** (user report): old code clamped peri to 0 for the semi-major axis while using the true eccentricity for the focus offset → inconsistent ellipse (apo marker ~40% too far out, vessel off the ellipse) whenever peri < 0. Fix: derive everything from true center distances rA = R+apo, rP = R+peri (no clamping) — sma and ecc derived from rA/rP are consistent by construction; scale fits rA; ellipse drawn first, Kerbin filled on top (occludes sub-surface arc, KSP map-view style); peri marker only when peri > 0 ("Pe below surface" label otherwise); vessel from true anomaly via r(ta) = a(1−e²)/(1+e·cos ta), drawn only above surface; impact guard when rP ≤ 0 or ecc ≥ 1. Mock-DOM verified with the exact live payload (Ap 206 km / Pe −407 km / ta 161°): apo marker exactly at ellipse right edge AND at true rA, vessel on ellipse (equation = 1.000) at computed alt 141.8 km vs live 141.7 km, plus circular-orbit, at-apoapsis and impact-guard cases — all PASS. Visual confirmation in flight PENDING (user reload)|
| Surface pro/retrograde "not persistent" (lock held keypress snapshot) | **FIXED 2026-12-20 (executor v0.8.2)**: user report — SURFPROGRADE/SURFRETROGRADE worked at keypress but stopped tracking ~20 s later (ascent) / minutes later (coast); re-pressing fixed it. Diagnosis from flight telemetry + command log: mode stayed RETROGRADE continuously between repeated presses, no intervening commands, same boot id → the lock was never overridden or released; `LOCK STEERING TO LOOKDIRUP(tSurfLockDir, tSurfLockUp)` read two globals set once at command time and never refreshed, so the ship held the keypress snapshot while the velocity vector rotated (kOS re-evaluates cooked locks every physics tick but reads CURRENT variable values — confirmed in kOS docs). Fix: main loop refreshes tSurfLockDir/tSurfLockUp every iteration while tSurfTrack is TRUE (set by SURF* targets, cleared by all others); at rest (<0.5 m/s) the last snapshot is held, at keypress at rest the lock holds current attitude via LOOKDIRUP(facing, shipUp). Verified in-game on the pad: REBOOT → boot.ks → banner "KMC executor v0.8.2", `PRINT tSurfTrack.` → False (variable exists — version proof), GUIDE SURFPROGRADE/SURFRETROGRADE/KILL all ACK with correct steering transitions (NONE→PROGRADE→RETROGRADE→NONE), no runtime errors. **In-flight tracking validation PENDING** (needs next flight: press SURFRETROGRADE during ascent/coast — it should now track continuously). Also learned: raw-socket telnet scripts that ignore IAC negotiation can attach and read the screen but their typed input silently vanishes — all helper scripts now reuse `bridge/telnet_client.py` (proper DO/DONT/WILL/WONT negotiation, XTERM/NAWS, paced typing)|
| Ascent profile cropped data + panel too small, want both profiles | **FIXED 2026-12-20** (user request): (1) Cropping — the ascent Y range only considered current/predicted/apoapsis values, so a lob that peaked earlier (e.g. 150 km) and descended with apo null drew its flown trace off the top (old code: peak point at y=−418 px on a 200 px canvas). Fix: ranges now scan the full flown history (flown max altitude ×1.08 and flown max downrange included in hMax/rawMaxDist). (2) Layout — both profiles are now always visible, stacked in a `#profiles` flex column: active one big on top (200 px canvas), inactive small below (124 px), swapping sizes AND order at 100 km ASL via `mode-ascent`/`mode-orbit` CSS classes (panel widened 252→340 px, active label highlighted). `updateContextPanel` draws BOTH canvases every update and toggles classes; `panelMode` initialized to null so the first update always applies classes. Mock-DOM verified: crop scenario (25-point trace entirely inside plot where old code cropped), first-update class application, swap ascent→orbit→ascent with correct classes both ways, both canvases drawn in every mode, orbit diagram in-bounds at both sizes, empty-history no-throw. Visual check PENDING (user reload)|
| Ascent profile must be phase-segmented (ascent OR descent, never mixed) | **IMPLEMENTED 2026-12-20** (user request): the ascent canvas now shows either the ascent segment (launch → first 100 km crossing; if 100 km never reached, up to the apex when past it, else live to now) or the descent segment (70 km atmosphere entry → ground, downrange re-based to 0 at entry) — never the exo-atmospheric "between", never a mix. Phase detection: last 70 km crossing direction (down + currently below 70 km → descent view; otherwise ascent view). A completed/frozen segment (coast above 100 km, or past-apex hop) hides the now-marker, now-separator, prediction and apo/peri lines (they describe current state, not the segment) and scales only to the segment's own data. Panel title switches ASCENT PROFILE / DESCENT PROFILE (`#ascent-title`). Mock-DOM verified across 8 scenarios: live ascent (all points + now-marker + prediction), frozen coast (trace stops at the 100 km crossing, coast samples excluded, no now-marker/prediction), descent (label DESCENT, trace = 70 km entry→now only, X re-based — first point at x=52 where un-rebased would be ~212, entry point inside plot at y=37 where un-scaled would be y=−102), landed (descent persists, no prediction), ascending through 70 km (stays ascent — no misclassification), small hop past apex (frozen 0→apex), empty history (no throw). Visual check PENDING (user reload). Note: sub-70 km hops have no descent view by design (descent is defined from atmosphere entry) — tell the user if they want an apex-based fallback for those|
| STAGE button blinks red/white when current stage is spent but rocket has dv | **IMPLEMENTED 2026-12-20** (user request, FR: "clignote en rouge et blanc quand l'étage actuel a un delta-v vide et qu'il reste du delta-v dans la fusée globale"): `updateStageAlert(p)` in dashboard.js toggles a `stage-empty` class on `#btn-stage` when `dv_stage` ≤ `DV_STAGE_EMPTY` (5 m/s) AND `dv_total` > `DV_ROCKET_MIN` (5 m/s); null/undefined dv never alerts (unknown ≠ empty). CSS `@keyframes stage-blink` (1 Hz, hard red/white alternation, red background + white text ↔ white background + red text). Called from `updateGauges` on every telemetry sample. Mock-DOM verified: 11-case logic matrix (spent+remaining → alert; live state dv_stage=dv_total=1386 → no alert; both empty → no alert; null/undefined → no alert; threshold edges 5/6 both sides), on→off transition clears the class, and end-to-end `updateGauges` wiring with a real flight payload (no alert live, alert when spent, clears when back). Visual check PENDING (user reload — will blink whenever a stage burns out mid-flight)|
| Pitch clamp [-10, 90] removed — full control | **IMPLEMENTED 2026-12-20 (executor v0.8.3 + core-api)**: user asked why pitch was limited to -10° (answer: PLAN 4.3 line 125 specified "clamp p to [-10, 90]", a safety-envelope decision), then explicitly authorized the deviation: "don't have any limit, I want full control". Removed the pitch clamp in BOTH places it existed: core-api `POST /api/commands` (`p = min(max(req.pitch, -10.0), 90.0)` → pass-through) and executor `handleGuide` HEADING branch (both `IF tP > 90` / `IF tP < -10` clamps deleted). The UI dial already allowed -90…+90, so dial values now pass through untouched end-to-end. Heading [0, 360] and roll [-180, 180] clamps retained (they match the dial ranges; offer extended to the user). Executor static syntax check PASS (braces/parens/strings, clamps confirmed gone, banner v0.8.3); core-api py_compile OK; deployed: executor v0.8.3 copied to the archive (activates on next CPU boot — user was in flight, ORBITING, so NO reboot was performed), core-api rebuilt + bridge restarted, telemetry flowing. In-game verification PENDING: after the next CPU boot, dial a pitch below -10° (e.g. -45) and confirm the rocket actually holds it and `cmd_p` telemetry shows the true value. Note: PLAN.md line 125 still documents the old [-10, 90] clamp — the course plan document was left untouched (user's call whether to update it)|
| Chaos mode (PLAN 5.5, Milestone 3) | **IMPLEMENTED 2026-12-20**: core-api `POST/GET /api/chaos` (in-memory flags: drop_next_ack, drop_next_command one-shots + drop_ack_prob persistent) + flags ride in the `GET /api/bridge/poll` response; bridge latches one-shots, swallows ACKs / skips command typing, caches dropped attempts so rows stay SENT until the dispatcher ACK-timeout (5 s) redelivers, and POSTs consumed one-shot clears back so server/UI state stays accurate. UI: chaos panel in the bottom row (Drop next ACK / Drop next cmd buttons, ACK-drop probability select, armed-flags readout in red, live counters redeliveries/deduped/acked/failed/naks), WS `chaos` messages update it instantly, 2 s refresh. Tests: 5 bridge unit tests PASS (one-shot latch across polls, exactly-one swallow, p=1.0/p=0, dropped-attempt caching + clear flush + redelivery-with-new-key typing, missing chaos key tolerance, persistent flag authority) + parser regression 25/25 + py_compile both services + app.js syntax OK. Deployed with all flags OFF; endpoints verified live (defaults off, poll carries chaos key, arm/disarm round-trip); bridge restarted after the arm test to purge any latch; telemetry flowing, zero CHAOS lines in logs. Recorded demo PENDING — script written at docs/demo-script.md (PLAN 5.6 steps adapted to the UI, with timing reference: 5 s ACK timeout + 1 s backoff ≈ 6–7 s per chaos cycle)|

## 5. Known limitations (honest list)

- `game_connected` is refreshed only by bridge polls: while the bridge
  is down it keeps its last value (observed live 2026-12-20 during the
  E4 bridge stop/start test — flag stayed `true` for the whole gap).
  The dispatcher is safe (`tick()` checks `bridge_alive()` first and
  recovers SENT rows); the dashboard footer now treats the vessel link
  as DOWN whenever the bridge is not alive (web/app.js fix, same day).
- Command channel latency, measured in flight 2026-12-21 (v0.9.0):
  STAGE avg 0.90 s, THROTTLE avg 1.00 s, GUIDE avg 2.33 s (max 11.2 s —
  consistent with 5 s ACK-timeout retries when an ACK is swallowed;
  retry/dedup recovered every one). Budget: up to 0.3 s bridge poll +
  ~0.3 s typing (10 ms/char) + kOS frame time. Was ~1 s at v0.8.x
  (20 ms/char + 1 char/frame read). Fine for staging/guidance, not for
  fast loops.
- Effective telemetry rate is **~3.3 Hz, not the 5 Hz gate**
  (measured 2026-12-21: median interval 303 ms over 1134 samples).
  `printTelemetry()` builds a ~1 KB JSON via ~60 string concatenations
  plus dozens of `SHIP:` accessor calls — ~0.3 s of kOS VM time per
  print, so the 0.2 s gate never binds. Candidate levers if 5 Hz is
  ever needed: raise `CONFIG:IPU` (default 150), slim the JSON, or
  split the print across frames. **Accepted as final by the user on
  2026-12-21 — no optimization pursued.**
- At high time warp the executor's frame rate drops — both the input
  read rate AND the effective telemetry rate collapse (the print is
  gated per frame; observed live 2026-12-20: UT jumped +70 202 s in
  ~5 min of real time and the flight ended SPLASHED). Commands and
  telemetry both need low warp. Raising `tTelemPeriod`'s rate does not
  fix warp.
- The executor's steering/throttle locks override manual stick input
  while active; break the script (Ctrl-C), send `GUIDE KILL` +
  `THROTTLE 0`, or hit `ABORT` (powers the computer off, locks die
  with it) to release control.
- Roll sign convention assumed positive = right wing down; verified
  only at pad state (roll=0) so far — confirm in flight.
- Single vessel, single CPU (plan decision; a two-CPU split was
  considered and rejected in favor of the plan's single-executor design).
- kOS telnet still lists **powered-off** CPUs; attaching to one
  "succeeds" and shows a frozen screen buffer (typed input goes
  nowhere). The bridge stays honest via the telemetry-freshness check
  (`game_connected` = false), but after powering a CPU back on,
  restart the bridge if telemetry does not resume on its own.
- **Boot-id collision on save revert — FIXED core-api side
  2026-12-20**: the boot id is the rounded universal time at executor
  start. Reverting a flight or loading a save rewinds game UT, so a
  new executor could receive the same boot id as an earlier session
  and the boot-change auto-reset did not fire (old/new history mixed;
  observed twice on 2026-12-20, e.g. boot 4780510 with met rewinding
  981.7 -> 43.9). Fix: `core-api/session.py` `detect_session_break()`
  also treats a game-clock rewind (ut decreasing by more than
  `REWIND_TOLERANCE_S` = 2 s) with an unchanged boot id as a session
  break and clears telemetry + broadcasts reset. The detector state
  (`last_ingested_ut`) is initialized from the DB's latest sample in
  the lifespan handler, so rewinds during core-api downtime are
  caught too. Unit-tested (8 cases incl. the observed collision,
  tolerance edges, warp forward, missing ut); verified live: no false
  positives on the normal forward flow. Residual edge (not fixed):
  a rewind smaller than the tolerance combined with a very short
  previous flight could still collide undetected — an executor-side
  random/finer boot-id component would close it completely.

## 6. Field bugs found in live flight (and fixed)

### 6.1 Stale state redelivery overwrote a newer command (2026-12-20, fixed same day)

**Symptom (user report, mid-ascent at ~70 km):** « I put the throttle to
0, it does go to 0, and one second later it goes back to 100, ruining my
ascent apoapsis. »

**Reconstruction from the outbox DB + a 1 Hz telemetry monitor log**
(both kept as evidence):

```text
21:46:33.3  THROTTLE 1.0 (d21de00a) enqueued  → applied (thr=1.0 at 21:46:36)
            its ACK is LOST on the terminal channel
21:46:36.7  THROTTLE 0.0 (3ffc7fa2) enqueued (user cuts throttle)
21:46:40    1.0 hits ACK timeout → PENDING (1 s backoff → due at :41)
            0.0 dispatches (old row not due yet) → ACKed 21:46:39.7
21:46:41    telemetry thr=0.0 ✓ (user's intent applied)
21:46:41    the stale 1.0 becomes due → REDELIVERED (attempt 2) → ACKed :41.5
21:46:43    telemetry thr=1.0, thrust 400 kN — the zombie overwrote the 0 ✗
```

**Root cause:** the outbox guarantees order of *first* delivery
(oldest-first, one SENT at a time), but under redelivery a stale row can
be re-sent *after* a newer row completed: the ACK-timeout backoff
delays the old row, letting the newer one overtake it, and state verbs
are not deduped — so the stale value was re-applied last. Pattern A as
originally implemented guaranteed at-least-once delivery and idempotent
re-application, but not *latest-wins* ordering under redelivery.

**Fix (core-api dispatcher + db, no executor change):** before a
state-class row is marked SENT (first delivery or redelivery), the
dispatcher checks for a newer row with the same verb already ACKed; if
one exists the old row is marked `SUPERSEDED` (terminal, never typed)
and a `superseded` WS event is broadcast. Event rows (STAGE/ABORT) are
never superseded — each is a distinct effect, deduped executor-side.
Schema CHECK constraint extended with `SUPERSEDED` (live migration +
schema.sql). UI: outbox shows the status, console logs the event,
`/api/stats` exposes a `superseded` counter.

**Verification:** 3 new dispatcher unit tests, incl. an exact
reproduction of the incident timeline (old THROTTLE 1.0 ACK-lost →
newer THROTTLE 0 ACKed → stale row due again → SUPERSEDED, attempts
stays 1, never re-sent) + event-rows-never-superseded +
different-verb-not-superseded. All 4 suites pass (parser 25, chaos,
dispatcher 11, session). Deployed 2026-12-20; live end-to-end
reproduction with the chaos flag pending (needs a flying/ready vessel).
