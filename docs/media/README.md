# Demo media

Deliverables for the PVL submission, referenced from the README
(§7 Demonstration) and `docs/demo.md`.

## `demo.mp4` — recorded demo video (DONE, 2026-12-21)

Screen recording of a real flight session (~34 MB): **takeoff, chaos
test (fault injection on the command channel), live view of the game
next to the dashboard, and landing**. Recorded with the stack running
(`docker compose up --build`, dashboard on http://localhost:8080) and
KSP 1.12.5 + kOS v1.6.0.1 — no simulators, no mocks.

The recording procedure and shot list are in `docs/demo-script.md`;
the experiments it demonstrates (E1–E5) are documented with real
captures in `docs/demo.md`.

## Captioned screenshots (PENDING)

Still to capture (suggested filenames and contents):

| File | Content |
|---|---|
| `pfd-ascent.png` | Full single-screen PFD during ascent (main shot) |
| `outbox-ack.png` | Outbox + console during a command: enqueued → SENT → ACKED with the ACK round-trip |
| `chaos-drop-ack.png` | Chaos panel armed + result: SENT → retry → ACKED, counters redeliveries+1 / deduped+1 (E3 centerpiece) |
| `queue-offline.png` / `queue-flush.png` | E2: PENDING rows while the game is closed, then ACKed after game start |
| `profiles-orbit.png` | In orbit: the profile swap (orbital big with vessel dot, ascent small) |
| `navball-surface.png` / `navball-orbit.png` | Navball close-up: prograde/retrograde markers + heading bug, in SURFACE then ORBIT frame mode |
| `stage-blink.png` | STAGE button blinking red/white (spent stage + remaining delta-v) |
| `superseded.png` | A SUPERSEDED row in the outbox (stale-redelivery bug fix, validation.md §6.1) |
| `bridge-gap.png` | E4: bridge stopped → frozen telemetry / bridge DOWN, then recovery |

Captions (English) will be added here and referenced from the README
once the files exist. Frames can also be extracted from `demo.mp4`
(ffmpeg, e.g. via a Docker ffmpeg image — not installed on the host).
