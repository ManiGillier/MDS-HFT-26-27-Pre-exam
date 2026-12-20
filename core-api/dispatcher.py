"""Dispatcher state machine for the command outbox (Pattern A).

Implements PLAN.md section 5.2:

    PENDING --(dispatcher picks up, attempts++)--> SENT --(ACK)--> ACKED
       ^                                        |
       |          (ACK timeout / NAK / bridge error,
       +---------- backoff 1s,2s,4s... cap 30s, max 5 attempts -> FAILED)

Delivery model (designed at implementation time, plan leaves compose
internals open):
- The bridge polls core-api (GET /api/bridge/poll) and reports whether
  the game link is up (game_connected). The poll doubles as a heartbeat.
- The dispatcher only marks rows SENT when the bridge is alive AND the
  game link is up. While the vessel is offline, rows stay PENDING
  (demo 5.6 step 1: commands queued with the game closed flush on start).
- One row in SENT at a time: orders are typed sequentially, one line at
  a time (plan 5.2). The next PENDING row is dispatched once the current
  SENT row leaves SENT (ACK, NAK, or timeout).
- If the bridge goes stale (no poll within bridge_stale seconds), SENT
  rows return to PENDING (at-least-once delivery: a command may be
  delivered more than once; the executor dedups event verbs).

The store is duck-typed: production uses the db module, tests use an
in-memory fake with the same function names (plan 7.2).
"""

import logging
import time

log = logging.getLogger("core-api.dispatcher")


class Dispatcher:
    def __init__(self, store, ack_timeout: float = 5.0, max_attempts: int = 5,
                 backoff_cap: float = 30.0, bridge_stale: float = 10.0,
                 now_fn=time.monotonic):
        self.store = store
        self.ack_timeout = ack_timeout
        self.max_attempts = max_attempts
        self.backoff_cap = backoff_cap
        self.bridge_stale = bridge_stale
        self.now_fn = now_fn

        self.last_poll: float | None = None
        self.game_connected = False
        self._bridge_was_alive = False

        self.counters = {
            "commands_sent": 0,
            "commands_acked": 0,
            "redeliveries": 0,
            "deduped_at_executor": 0,
            "naks": 0,
            "commands_failed": 0,
            "superseded": 0,
        }

    # ---- bridge heartbeat ----

    def note_poll(self, game_connected: bool) -> None:
        """Record a bridge poll (heartbeat) and its game-link state."""
        self.last_poll = self.now_fn()
        self.game_connected = game_connected

    def bridge_alive(self) -> bool:
        if self.last_poll is None:
            return False
        return (self.now_fn() - self.last_poll) < self.bridge_stale

    # ---- main state machine ----

    def tick(self) -> list[dict]:
        """One dispatcher pass. Returns transition events to broadcast."""
        events: list[dict] = []
        alive = self.bridge_alive()

        if not alive:
            if self._bridge_was_alive:
                log.warning("Bridge stale (no poll for %.0fs) — recovering SENT rows",
                            self.bridge_stale)
                for row in self.store.cmd_recover_sent():
                    events.append({"event": "recovered", "command": row})
            self._bridge_was_alive = False
            return events

        self._bridge_was_alive = True

        if not self.game_connected:
            # Vessel offline: leave rows PENDING, they flush on connect.
            return events

        # ACK timeout pass: SENT rows past the deadline retry or fail.
        for row, event in self.store.cmd_check_timeouts(
                self.ack_timeout, self.max_attempts, self.backoff_cap):
            if event == "retry":
                self.counters["redeliveries"] += 1
                log.info("ACK timeout for %s (attempts=%d) — back to PENDING",
                         row["short_id"], row["attempts"])
            else:
                self.counters["commands_failed"] += 1
                log.warning("Command %s FAILED after %d attempts",
                            row["short_id"], row["attempts"])
            events.append({"event": event, "command": row})

        # Dispatch pass: one row in SENT at a time. State commands are
        # latest-wins: a stale (re)delivery is never sent when a newer
        # same-verb row is already ACKed — the old row is marked
        # SUPERSEDED instead (field bug 2026-12-20: a redelivered
        # THROTTLE 1.0 overwrote a newer ACKed THROTTLE 0 mid-ascent).
        # Event rows (STAGE/ABORT) are never superseded: each is a
        # distinct effect and the executor dedups them by cmdId.
        if not self.store.cmd_sent_rows():
            for cand in self.store.cmd_due_pending(limit=8):
                if cand.get("cmd_class") == "state":
                    newer = self.store.cmd_newer_acked_same_verb(cand)
                    if newer:
                        row = self.store.cmd_supersede(cand["id"], newer)
                        if row:
                            self.counters["superseded"] += 1
                            log.info(
                                "Superseding stale %s %s (newer %s already ACKed)",
                                row["verb"], row["short_id"], newer)
                            events.append({"event": "superseded", "command": row})
                        continue
                row = self.store.cmd_mark_sent(cand["id"])
                self.counters["commands_sent"] += 1
                log.info("Dispatching %s %s (attempt %d)",
                         row["verb"], row["short_id"], row["attempts"])
                events.append({"event": "sent", "command": row})
                break

        return events

    # ---- ACK / NAK from the bridge ----

    def handle_ack(self, short_id: str, dup: bool = False) -> dict | None:
        """Mark a SENT row ACKED. Returns the event, or None if not SENT."""
        row = self.store.cmd_mark_acked(short_id)
        if row is None:
            log.warning("ACK for unknown/non-SENT command %s — ignoring", short_id)
            return None
        self.counters["commands_acked"] += 1
        if dup:
            self.counters["deduped_at_executor"] += 1
            log.info("ACK %s (DUP — executor deduped the redelivery)", short_id)
        else:
            log.info("ACK %s", short_id)
        return {"event": "acked", "command": row, "dup": dup}

    def handle_nak(self, short_id: str, reason: str) -> dict | None:
        """Handle a NAK: retry with backoff or FAILED at max attempts."""
        result = self.store.cmd_mark_nak(
            short_id, reason, self.max_attempts, self.backoff_cap)
        if result is None:
            log.warning("NAK for unknown/non-SENT command %s — ignoring", short_id)
            return None
        row, event = result
        self.counters["naks"] += 1
        if event == "failed":
            self.counters["commands_failed"] += 1
        log.warning("NAK %s (%s) — %s", short_id, reason, event)
        return {"event": event, "command": row, "reason": reason}