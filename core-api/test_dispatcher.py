"""Dispatcher state-machine tests (PLAN.md 7.2).

Uses an in-memory fake store + controllable clock to drive
ACK/timeout/crash scenarios and assert state transitions:
- PENDING -> SENT -> ACKED
- ACK timeout -> PENDING with backoff -> redelivery
- max attempts -> FAILED
- bridge stale -> SENT recovered to PENDING
- game offline -> no dispatch (rows stay PENDING)
- NAK -> retry with backoff, repeated NAKs -> FAILED
- dup ACK -> deduped counter
"""

import sys
import os
import uuid

sys.path.insert(0, os.path.dirname(__file__))

from dispatcher import Dispatcher


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class FakeStore:
    """In-memory command store with the same interface as db.py."""

    def __init__(self, clock):
        self.clock = clock
        self.rows = {}  # id -> row dict

    def _now(self):
        return self.clock.t

    def insert(self, short_id, verb, payload, cmd_class):
        row = {
            "id": str(uuid.uuid4()),
            "short_id": short_id,
            "verb": verb,
            "payload": payload,
            "cmd_class": cmd_class,
            "status": "PENDING",
            "attempts": 0,
            "created_at": self._now(),
            "updated_at": self._now(),
            "next_attempt_at": self._now(),
            "acked_at": None,
            "last_error": None,
        }
        self.rows[row["id"]] = row
        return dict(row)

    def cmd_due_pending(self, limit=1):
        due = [r for r in self.rows.values()
               if r["status"] == "PENDING" and r["next_attempt_at"] <= self._now()]
        due.sort(key=lambda r: r["created_at"])
        return [dict(r) for r in due[:limit]]

    def cmd_sent_rows(self):
        sent = [r for r in self.rows.values() if r["status"] == "SENT"]
        sent.sort(key=lambda r: r["created_at"])
        return [dict(r) for r in sent]

    def cmd_mark_sent(self, row_id):
        r = self.rows[row_id]
        r["status"] = "SENT"
        r["attempts"] += 1
        r["updated_at"] = self._now()
        return dict(r)

    def cmd_check_timeouts(self, ack_timeout_s, max_attempts, backoff_cap_s):
        transitions = []
        for r in list(self.rows.values()):
            if r["status"] == "SENT" and r["updated_at"] + ack_timeout_s <= self._now():
                if r["attempts"] >= max_attempts:
                    r["status"] = "FAILED"
                    r["last_error"] = "max attempts exhausted"
                    r["updated_at"] = self._now()
                    transitions.append((dict(r), "failed"))
                else:
                    backoff = min(2.0 ** (r["attempts"] - 1), backoff_cap_s)
                    r["status"] = "PENDING"
                    r["next_attempt_at"] = self._now() + backoff
                    r["last_error"] = "ack timeout"
                    r["updated_at"] = self._now()
                    transitions.append((dict(r), "retry"))
        return transitions

    def cmd_recover_sent(self):
        recovered = []
        for r in self.rows.values():
            if r["status"] == "SENT":
                r["status"] = "PENDING"
                r["next_attempt_at"] = self._now()
                r["updated_at"] = self._now()
                recovered.append(dict(r))
        return recovered

    def cmd_mark_acked(self, short_id):
        for r in self.rows.values():
            if r["short_id"] == short_id and r["status"] == "SENT":
                r["status"] = "ACKED"
                r["acked_at"] = self._now()
                r["updated_at"] = self._now()
                return dict(r)
        return None

    def cmd_mark_nak(self, short_id, reason, max_attempts, backoff_cap_s):
        for r in self.rows.values():
            if r["short_id"] == short_id and r["status"] == "SENT":
                if r["attempts"] >= max_attempts:
                    r["status"] = "FAILED"
                    r["last_error"] = f"nak: {reason}"
                    r["updated_at"] = self._now()
                    return (dict(r), "failed")
                backoff = min(2.0 ** (r["attempts"] - 1), backoff_cap_s)
                r["status"] = "PENDING"
                r["next_attempt_at"] = self._now() + backoff
                r["last_error"] = f"nak: {reason}"
                r["updated_at"] = self._now()
                return (dict(r), "retry")
        return None

    def cmd_newer_acked_same_verb(self, row):
        newer = [r for r in self.rows.values()
                 if r["verb"] == row["verb"] and r["status"] == "ACKED"
                 and r["created_at"] > row["created_at"]]
        if not newer:
            return None
        newer.sort(key=lambda r: r["created_at"])
        return newer[-1]["short_id"]

    def cmd_supersede(self, row_id, by_short_id):
        r = self.rows[row_id]
        if r["status"] != "PENDING":
            return None
        r["status"] = "SUPERSEDED"
        r["last_error"] = f"superseded by newer {by_short_id}"
        r["updated_at"] = self._now()
        return dict(r)


def make_dispatcher():
    clock = FakeClock()
    store = FakeStore(clock)
    d = Dispatcher(store=store, ack_timeout=5.0, max_attempts=5,
                   backoff_cap=30.0, bridge_stale=10.0, now_fn=clock)
    return clock, store, d


def test_happy_path_pending_sent_acked():
    clock, store, d = make_dispatcher()
    store.insert("aa000001", "STAGE", {}, "event")

    # No bridge poll yet -> no dispatch
    assert d.tick() == []
    assert store.rows[list(store.rows)[0]]["status"] == "PENDING"

    # Bridge polls with game connected -> dispatch on next tick
    d.note_poll(game_connected=True)
    events = d.tick()
    assert len(events) == 1 and events[0]["event"] == "sent"
    row = events[0]["command"]
    assert row["status"] == "SENT" and row["attempts"] == 1
    assert d.counters["commands_sent"] == 1

    # One in flight: a second PENDING row is not dispatched yet
    store.insert("aa000002", "ABORT", {}, "event")
    assert d.tick() == []

    # ACK arrives -> ACKED, then next row dispatches
    ev = d.handle_ack("aa000001")
    assert ev["event"] == "acked"
    assert d.counters["commands_acked"] == 1
    events = d.tick()
    assert len(events) == 1 and events[0]["command"]["short_id"] == "aa000002"
    print("PASS happy path PENDING->SENT->ACKED + one-in-flight")


def test_ack_timeout_redelivery_and_backoff():
    clock, store, d = make_dispatcher()
    store.insert("bb000001", "STAGE", {}, "event")
    d.note_poll(game_connected=True)
    d.tick()  # -> SENT, attempts=1

    # Keep the bridge heartbeat alive but never ACK
    clock.advance(6.0)  # past ack_timeout=5
    d.note_poll(game_connected=True)
    events = d.tick()
    assert len(events) == 1 and events[0]["event"] == "retry"
    row = events[0]["command"]
    assert row["status"] == "PENDING" and row["attempts"] == 1
    assert d.counters["redeliveries"] == 1
    # Backoff for attempts=1 is 1s: not yet due
    assert d.tick() == []

    # After backoff elapses -> redelivered (attempts=2)
    clock.advance(1.0)
    d.note_poll(game_connected=True)
    events = d.tick()
    assert len(events) == 1 and events[0]["event"] == "sent"
    assert events[0]["command"]["attempts"] == 2
    print("PASS ack timeout -> retry with backoff -> redelivery")


def test_max_attempts_failed():
    clock, store, d = make_dispatcher()
    store.insert("cc000001", "STAGE", {}, "event")
    d.note_poll(game_connected=True)

    for attempt in range(1, 6):
        d.tick()  # dispatch (attempt N)
        row = list(store.rows.values())[0]
        assert row["status"] == "SENT", f"attempt {attempt}: {row['status']}"
        assert row["attempts"] == attempt
        clock.advance(6.0)  # past ACK timeout
        d.note_poll(game_connected=True)
        events = d.tick()  # timeout pass
        if attempt < 5:
            assert events[0]["event"] == "retry"
            # wait out the backoff before next dispatch
            backoff = min(2.0 ** (attempt - 1), 30.0)
            clock.advance(backoff)
            d.note_poll(game_connected=True)
        else:
            assert events[0]["event"] == "failed"
    row = list(store.rows.values())[0]
    assert row["status"] == "FAILED"
    assert d.counters["commands_failed"] == 1
    print("PASS max attempts -> FAILED")


def test_bridge_stale_recovers_sent():
    clock, store, d = make_dispatcher()
    store.insert("dd000001", "STAGE", {}, "event")
    d.note_poll(game_connected=True)
    d.tick()  # -> SENT
    assert list(store.rows.values())[0]["status"] == "SENT"

    # Bridge dies: no more polls. After bridge_stale, tick recovers.
    clock.advance(11.0)
    events = d.tick()
    assert len(events) == 1 and events[0]["event"] == "recovered"
    assert list(store.rows.values())[0]["status"] == "PENDING"

    # Bridge returns, game connected -> redelivers
    d.note_poll(game_connected=True)
    events = d.tick()
    assert events[0]["event"] == "sent"
    assert events[0]["command"]["attempts"] == 2
    print("PASS bridge stale -> SENT recovered to PENDING -> redelivery")


def test_game_offline_no_dispatch():
    clock, store, d = make_dispatcher()
    store.insert("ee000001", "STAGE", {}, "event")
    store.insert("ee000002", "ABORT", {}, "event")

    # Bridge alive but game link down (game closed)
    d.note_poll(game_connected=False)
    for _ in range(5):
        clock.advance(1.0)
        d.note_poll(game_connected=False)
        assert d.tick() == []
    assert all(r["status"] == "PENDING" for r in store.rows.values())
    assert all(r["attempts"] == 0 for r in store.rows.values())

    # Game comes up -> flush in order (oldest first)
    d.note_poll(game_connected=True)
    events = d.tick()
    assert events[0]["command"]["short_id"] == "ee000001"
    print("PASS game offline -> rows stay PENDING, flush on connect in order")


def test_nak_retry_then_failed():
    clock, store, d = make_dispatcher()
    store.insert("ff000001", "GUIDE", {"target": "UP"}, "state")
    d.note_poll(game_connected=True)
    d.tick()  # -> SENT attempts=1

    ev = d.handle_nak("ff000001", "badargs")
    assert ev["event"] == "retry"
    assert d.counters["naks"] == 1
    row = list(store.rows.values())[0]
    assert row["status"] == "PENDING" and row["last_error"] == "nak: badargs"

    # NAK on every attempt -> FAILED at max attempts
    for attempt in range(2, 6):
        clock.advance(31.0)  # wait out any backoff
        d.note_poll(game_connected=True)
        d.tick()  # red dispatch
        ev = d.handle_nak("ff000001", "badargs")
        if attempt < 5:
            assert ev["event"] == "retry"
        else:
            assert ev["event"] == "failed"
    assert list(store.rows.values())[0]["status"] == "FAILED"
    print("PASS NAK -> retry with backoff -> FAILED at max attempts")


def test_dup_ack_counts_dedup():
    clock, store, d = make_dispatcher()
    store.insert("ab000001", "STAGE", {}, "event")
    d.note_poll(game_connected=True)
    d.tick()  # SENT attempts=1
    clock.advance(6.0)
    d.note_poll(game_connected=True)
    d.tick()  # timeout -> PENDING (redelivery)
    clock.advance(1.0)
    d.note_poll(game_connected=True)
    d.tick()  # redelivered, attempts=2

    # Executor deduped: ACK with DUP flag
    ev = d.handle_ack("ab000001", dup=True)
    assert ev["event"] == "acked" and ev["dup"] is True
    assert d.counters["deduped_at_executor"] == 1
    assert d.counters["commands_acked"] == 1
    print("PASS dup ACK -> deduped_at_executor counter")


def test_ack_for_unknown_ignored():
    clock, store, d = make_dispatcher()
    assert d.handle_ack("zz000000") is None
    assert d.handle_nak("zz000000", "badverb") is None
    print("PASS ACK/NAK for unknown command ignored")


def test_stale_state_redelivery_superseded():
    """Field bug 2026-12-20 (live flight): THROTTLE 1.0 loses its ACK,
    the newer THROTTLE 0 is dispatched and ACKed first, then the stale
    1.0 becomes due again — it must be SUPERSEDED, never re-typed
    (latest-wins for state commands)."""
    clock, store, d = make_dispatcher()
    old = store.insert("aa000001", "THROTTLE", {"value": 1.0}, "state")
    clock.advance(1.0)
    new = store.insert("aa000002", "THROTTLE", {"value": 0.0}, "state")
    d.note_poll(game_connected=True)
    d.tick()  # old -> SENT (oldest first)
    assert store.rows[old["id"]]["status"] == "SENT"

    # old's ACK is lost: timeout -> PENDING with 1 s backoff (due at t=8)
    clock.advance(6.0)  # t=7
    d.note_poll(game_connected=True)
    d.tick()
    assert store.rows[old["id"]]["status"] == "PENDING"
    # new dispatches in the same tick (old's backoff not elapsed)
    assert store.rows[new["id"]]["status"] == "SENT"
    d.handle_ack("aa000002")
    assert store.rows[new["id"]]["status"] == "ACKED"

    # old becomes due again -> SUPERSEDED, never re-sent
    clock.advance(10.0)  # t=17
    d.note_poll(game_connected=True)
    events = d.tick()
    assert store.rows[old["id"]]["status"] == "SUPERSEDED"
    assert store.rows[old["id"]]["attempts"] == 1  # never re-typed
    assert d.counters["superseded"] == 1
    assert any(e["event"] == "superseded" for e in events)
    assert not any(e["event"] == "sent" for e in events)
    print("PASS stale state redelivery superseded (latest-wins)")


def test_event_rows_never_superseded():
    """STAGE/ABORT are distinct effects: a redelivered event row is
    always re-sent (the executor dedups it), never superseded."""
    clock, store, d = make_dispatcher()
    old = store.insert("aa000003", "STAGE", {}, "event")
    clock.advance(1.0)
    new = store.insert("aa000004", "STAGE", {}, "event")
    d.note_poll(game_connected=True)
    d.tick()  # old -> SENT
    clock.advance(6.0)  # t=7
    d.note_poll(game_connected=True)
    d.tick()  # old timeout -> PENDING; new -> SENT
    assert store.rows[new["id"]]["status"] == "SENT"
    d.handle_ack("aa000004")
    clock.advance(10.0)  # t=17
    d.note_poll(game_connected=True)
    events = d.tick()
    assert store.rows[old["id"]]["status"] == "SENT"
    assert store.rows[old["id"]]["attempts"] == 2
    assert d.counters["superseded"] == 0
    assert any(e["event"] == "sent" and e["command"]["short_id"] == "aa000003"
               for e in events)
    print("PASS event rows never superseded")


def test_different_verb_not_superseded():
    """Supersede is per channel (verb): a newer ACKed GUIDE must not
    suppress an older pending THROTTLE."""
    clock, store, d = make_dispatcher()
    old = store.insert("aa000005", "THROTTLE", {"value": 1.0}, "state")
    clock.advance(1.0)
    g = store.insert("aa000006", "GUIDE", {"target": "UP"}, "state")
    d.note_poll(game_connected=True)
    d.tick()  # old THROTTLE -> SENT
    clock.advance(6.0)  # t=7
    d.note_poll(game_connected=True)
    d.tick()  # old timeout -> PENDING; GUIDE -> SENT
    assert store.rows[g["id"]]["status"] == "SENT"
    d.handle_ack("aa000006")  # GUIDE ACKed
    clock.advance(10.0)  # t=17
    d.note_poll(game_connected=True)
    d.tick()  # old THROTTLE due again
    assert store.rows[old["id"]]["status"] == "SENT"
    assert store.rows[old["id"]]["attempts"] == 2
    assert d.counters["superseded"] == 0
    print("PASS different verb not superseded")


if __name__ == "__main__":
    test_happy_path_pending_sent_acked()
    test_ack_timeout_redelivery_and_backoff()
    test_max_attempts_failed()
    test_bridge_stale_recovers_sent()
    test_game_offline_no_dispatch()
    test_nak_retry_then_failed()
    test_dup_ack_counts_dedup()
    test_ack_for_unknown_ignored()
    test_stale_state_redelivery_superseded()
    test_event_rows_never_superseded()
    test_different_verb_not_superseded()
    print("\nALL DISPATCHER TESTS PASSED")
