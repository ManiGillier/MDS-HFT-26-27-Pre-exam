# Demo media

Deliverables for the PVL submission, referenced from the README
(§7 Demonstration) and `docs/demo.md`. Everything here is real capture
from the recorded session — no mocks, no simulators (KSP 1.12.5 +
kOS v1.6.0.1, stack via `docker compose up --build`).

## `demo.mp4` — recorded demo video (2026-12-21, ~34 MB)

A real flight session: **takeoff, chaos test (fault injection on the
command channel), live game view next to the dashboard, deorbit,
parachute descent and landing**. The recording procedure is in
`docs/demo-script.md`; the experiments are documented with real
captures in `docs/demo.md`.

## Captioned screenshots (2026-12-21) — frames extracted from `demo.mp4`

Extracted with ffmpeg (via a Docker `python:3.13-slim` + `imageio-ffmpeg`
container, script `scripts/dev/extract_frames.py`) at the timestamps
given by the pilot. Captions verified against the actual frames.

| File | Video ts | Caption |
|---|---|---|
| `pfd-liftoff.png` | 00:18 | Liftoff — the complete single-screen PFD beside the live game view: navball with prograde/retrograde markers and heading bug, velocity/altitude tapes, ascent profile (altitude vs downrange) with ballistic prediction, orbital profile, systems column (delta-v per stage, fuel, mass, thrust), command bar with heading/pitch/roll dials and throttle, live console, durable outbox and chaos panel. |
| `staging-boosters.png` | 01:08 | Booster staging at ~17 km in the max-Q region: the STAGE command flows through the outbox — console shows `STAGE … → SENT (attempt 1)` then `retry (ack timeout)` after a lost ACK; the ascent profile plots flown vs predicted vs apoapsis. |
| `chaos-ack-loss-retry.png` | 01:34 | Chaos mode with **ACK drop: 50%**: the console shows the full at-least-once cycle `enqueued → SENT (attempt 1) → retry (ack timeout) → SENT (attempt 2)`; the outbox row sits at SENT attempt 2 and the redeliveries counter climbs. |
| `superseded.png` | 02:07 | The stale-redelivery fix demonstrated live: console logs `THROTTLE … → SUPERSEDED (newer THROTTLE already ACKed — stale redelivery skipped)` and the outbox shows the SUPERSEDED row — a redelivered stale command never overwrites a newer ACKed one (latest-wins coalescing, `validation.md` §6.1). |
| `circularization-prograde.png` | 05:03 | Above 100 km the profiles swap: ORBITAL PROFILE big (Pe 65.8 km / Ap 108.5 km, vessel dot on the ellipse) with ASCENT PROFILE small below; NAV: ORBIT mode during the circularization burn. |
| `drop-next-cmd-failed.png` | 06:46 | Drop-next-cmd armed repeatedly: the command is never typed, retries climb attempt 2→5 and the row ends **FAILED max attempts exhausted** (red row, ATT 5) — the outbox gives up cleanly instead of retrying forever. RETROGRADE hold active (green button). |
| `deorbit-capsule-separation.png` | 07:13 | Deorbit and capsule separation: the burn lowered periapsis to 1.8 km (orbital profile), the separation STAGE command is ACKed in console and outbox, and two craft are visible in the game view. |
| `descent-profile-parachutes.png` | 08:16 | Parachute descent with the **DESCENT PROFILE** panel: phase-segmented descent curve (entry → ground) with flown vs predicted and the current marker at 49.7 km; SURFRETROGRADE hold ACKed (surface-frame guidance) and the parachute STAGE ACKed. |
| `landed.png` | 10:02 | Landed: capsule on the ground, the complete descent curve in the DESCENT PROFILE panel, and the final `GUIDE KILL → ACKed` releasing the steering lock. Session counters: 249 sent · 206 acked · 41 redeliveries · 1 deduped · 2 failed. |

Note: the frames also revealed a 5 Hz regression (history buffer sized
for 1 Hz, so max-Q/max-G aged out after ~2 minutes) — fixed the same
day (`MAX_HISTORY` 600 → 3000, see commit history).
