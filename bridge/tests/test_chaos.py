"""Unit tests for bridge chaos mode (PLAN 5.5).

Covers the flag latching/consumption logic and the wiring in
_handle_line / _poll_commands, with fake telnet lines and a fake
urlopen — no network, no game.
"""

import json
import sys
import os
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bridge as bridge_module
from bridge import Bridge


class FakeLine:
    def __init__(self, **kw):
        self.is_telemetry = False
        self.telemetry = None
        self.is_ack = False
        self.ack_id = None
        self.ack_dup = False
        self.is_nak = False
        self.nak_id = None
        self.nak_reason = None
        self.clean = ""
        for k, v in kw.items():
            setattr(self, k, v)


def ack_line(sid, dup=False):
    return FakeLine(is_ack=True, ack_id=sid, ack_dup=dup)


class FakeResp:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def make_bridge():
    b = Bridge()
    b.posted_acks = []
    b._post_ack = lambda sid, dup=False, nak=None: b.posted_acks.append((sid, dup, nak))
    b.typed = []
    b._type_line = lambda line: b.typed.append(line)
    b.client = object()  # non-None so _poll_commands proceeds
    b.attached = True
    b.last_telemetry_time = time.monotonic()
    return b


def test_ack_one_shot_latch_and_consume():
    b = make_bridge()
    # Server passes the one-shot flag once, then reports it false.
    b._chaos_update_from_poll({"drop_next_ack": True, "drop_ack_prob": 0.0})
    b._chaos_update_from_poll({"drop_next_ack": False, "drop_ack_prob": 0.0})
    assert b.chaos_drop_next_ack is True, "one-shot must latch across polls"
    # First ACK is swallowed, flag consumed, server clear pending.
    b._handle_line(ack_line("aa000001"))
    assert b.posted_acks == [], "dropped ACK must not be reported"
    assert b.chaos_drop_next_ack is False
    assert "drop_next_ack" in b.chaos_pending_clear
    # Second ACK goes through normally.
    b._handle_line(ack_line("aa000002"))
    assert b.posted_acks == [("aa000002", False, None)]
    print("PASS ACK one-shot: latches across polls, swallows exactly one ACK")


def test_ack_probability():
    b = make_bridge()
    b._chaos_update_from_poll({"drop_ack_prob": 1.0})
    b._handle_line(ack_line("bb000001"))
    b._handle_line(ack_line("bb000002"))
    assert b.posted_acks == [], "p=1.0 must drop every ACK"
    b._chaos_update_from_poll({"drop_ack_prob": 0.0})
    b._handle_line(ack_line("bb000003"))
    assert b.posted_acks == [("bb000003", False, None)]
    print("PASS ACK probability: p=1.0 drops all, p=0 drops none")


def test_command_one_shot_and_retry_key():
    b = make_bridge()
    payload = {
        "commands": [{"short_id": "cc000001", "attempts": 1, "line": "STAGE cc000001"}],
        "chaos": {"drop_next_command": True, "drop_ack_prob": 0.0},
    }
    requests = []

    def fake_urlopen(url, timeout=3, data=None):
        u = url.full_url if hasattr(url, "full_url") else url
        requests.append((u, data))
        return FakeResp(payload)

    real_urlopen = bridge_module.urllib.request.urlopen
    bridge_module.urllib.request.urlopen = fake_urlopen
    try:
        b._poll_commands()
        assert b.typed == [], "dropped command must not be typed"
        assert ("cc000001", 1) in b.typed_cache, "dropped attempt must be cached"
        assert b.chaos_drop_next_command is False, "flag consumed"
        assert "drop_next_command" in b.chaos_pending_clear
        # Same attempt polled again: the pending clear is flushed first
        # (POST to /api/chaos), then the cache prevents re-typing.
        payload["chaos"] = {"drop_next_command": False, "drop_ack_prob": 0.0}
        b._poll_commands()
        assert b.typed == [], "cached attempt must not be re-typed"
        assert b.chaos_pending_clear == set(), "clear must be flushed"
        clear_posts = [r for r in requests if r[0].endswith("/api/chaos")]
        assert clear_posts, "consumed one-shot must be cleared server-side"
        # Dispatcher redelivers with attempts=2 (new key): typed now.
        payload["commands"] = [{"short_id": "cc000001", "attempts": 2, "line": "STAGE cc000001"}]
        b._poll_commands()
        assert b.typed == ["STAGE cc000001"], "redelivery (new attempts) must be typed"
    finally:
        bridge_module.urllib.request.urlopen = real_urlopen
    print("PASS command one-shot: dropped attempt cached, clear flushed, redelivery typed")


def test_poll_without_chaos_key_keeps_defaults():
    b = make_bridge()
    payload = {"commands": []}  # no chaos key — older core-api
    real_urlopen = bridge_module.urllib.request.urlopen
    bridge_module.urllib.request.urlopen = lambda url, timeout=3: FakeResp(payload)
    try:
        b._poll_commands()  # must not raise
        assert b.chaos_drop_ack_prob == 0.0
    finally:
        bridge_module.urllib.request.urlopen = real_urlopen
    print("PASS poll without chaos key -> defaults, no crash")


def test_probability_flag_is_authoritative():
    b = make_bridge()
    b._chaos_update_from_poll({"drop_ack_prob": 0.5})
    assert b.chaos_drop_ack_prob == 0.5
    b._chaos_update_from_poll({"drop_ack_prob": 0.0})
    assert b.chaos_drop_ack_prob == 0.0, "persistent flag must follow the server"
    print("PASS probability flag follows server (persistent, authoritative)")


if __name__ == "__main__":
    test_ack_one_shot_latch_and_consume()
    test_ack_probability()
    test_command_one_shot_and_retry_key()
    test_poll_without_chaos_key_keeps_defaults()
    test_probability_flag_is_authoritative()
    print("\nALL CHAOS TESTS PASSED")
