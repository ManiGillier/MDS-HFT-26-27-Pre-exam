# KMC recorded demo script (PLAN 5.6)

Screen-record this whole session for the PVL submission. The dashboard
is at http://localhost:8080 — keep the browser, the game, and a terminal
with `docker compose logs -f bridge core-api` visible.

Timing reference: dispatcher ACK timeout = 5 s, retry backoff
1 s, 2 s, 4 s… (cap 30 s), max 5 attempts. So a dropped ACK or command
resolves in roughly 6–7 s.

## Step 1 — Stack running, game closed: commands queue up

1. Quit KSP (or don't start it). The bridge retry backoff is visible in
   its log; the dashboard top-right shows the link DOWN.
2. From the UI, click **STAGE** then **ABORT**.
3. **Observe:** the outbox table shows both rows **PENDING**; the
   console logs `enqueued …`; the dispatcher log shows no dispatch
   (game offline). Counters in the outbox header and chaos panel stay
   at zero ACKs.

## Step 2 — Start the game: queued commands flush

1. Start KSP, load the vessel, open the kOS terminal (telnet on),
   power the CPU (boot.ks auto-runs the executor).
2. **Observe:** telemetry goes live on the dashboard within seconds;
   the bridge log shows attach; the two queued rows flip PENDING →
   SENT → **ACKED** in order, each with its ACK round-trip in the
   console. (ABORT powers the CPU off — reboot it for the next steps.)

## Step 3 — Drop-next-ACK: redelivery + executor dedup

1. In the **CHAOS** panel (bottom right), click **Drop next ACK**.
   The flags readout turns red: `drop-next-ACK`.
2. Click **STAGE** once.
3. **Observe:** the bridge log shows `CHAOS: swallowed ACK …` — the
   executor applied the stage, but core-api never hears the ACK, so the
   row stays **SENT**. After ~5 s the dispatcher times out, backs off
   1 s, and redelivers (attempt 2). The executor sees the duplicate and
   answers `ACK … DUP`; the bridge reports it; the row flips to
   **ACKED** with `[deduped at executor]` in the console.
4. **Counters move:** redeliveries +1, deduped +1 — and the rocket
   staged **exactly once** (watch the stage number / the vehicle).
5. Repeat with **ACK drop: 25%** selected for a probabilistic variant.

## Step 4 — Drop-next-command: retry/backoff

1. Click **Drop next cmd**, then **STAGE**.
2. **Observe:** the bridge log shows `CHAOS: dropped command … before
   delivery` — the row stays **SENT** with no ACK. After the 5 s
   timeout + 1 s backoff, the dispatcher redelivers (attempt 2), the
   bridge types it, and it ACKs normally. The console shows the retry
   event; the redeliveries counter moves.

## Step 5 — Kill the bridge mid-flight

1. In a terminal: `docker compose stop bridge`.
2. **Observe:** telemetry stops (dashboard link DOWN, plots freeze);
   any SENT row stays SENT.
3. `docker compose start bridge`.
4. **Observe:** the bridge re-attaches (log), telemetry resumes, and
   any stuck SENT row recovers to PENDING then re-delivers
   (`recovered to PENDING (bridge loss)` in the console).

## Step 6 — Quit the game

1. Quit KSP.
2. **Observe:** bridge reconnect backoff in its log (1 s → 2 s → 4 s…
   cap 30 s); the dashboard shows the vessel offline; the outbox holds
   new commands as PENDING again (back to step 1 state).

## Notes for the narrative

- All chaos actions are timestamped in the core-api log
  (`CHAOS armed: …`) and the bridge log (`CHAOS: swallowed/dropped/cleared …`).
- The exactly-once claim to highlight: in step 3 the stage command was
  *delivered twice* but *executed once* — at-least-once delivery +
  idempotent effect (executor dedup by command id).
- Keep the recording under ~5 minutes; steps 1–5 are the required ones.
