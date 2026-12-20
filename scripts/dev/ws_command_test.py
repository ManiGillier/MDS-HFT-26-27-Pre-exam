#!/usr/bin/env python3
"""ws_command_test.py — verify command events arrive over WebSocket.

Connects to the core-api WS endpoint, enqueues a command via the REST
API, and prints all WS messages received for ~8 seconds. Validates the
exact data path the browser dashboard uses.
"""
import base64
import json
import os
import socket
import struct
import time
import urllib.request

WS_HOST = "127.0.0.1"
WS_PORT = 8000
API = "http://127.0.0.1:8000"


def ws_connect():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect((WS_HOST, WS_PORT))
    key = base64.b64encode(os.urandom(16)).decode()
    req = (
        f"GET /ws/telemetry HTTP/1.1\r\n"
        f"Host: {WS_HOST}:{WS_PORT}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n\r\n"
    )
    s.sendall(req.encode())
    resp = b""
    while b"\r\n\r\n" not in resp:
        resp += s.recv(4096)
    assert b"101" in resp.split(b"\r\n")[0], f"handshake failed: {resp[:200]}"
    return s


def ws_recv_msg(s, timeout=8.0):
    """Receive one text message (server frames are unmasked)."""
    s.settimeout(timeout)
    header = b""
    while len(header) < 2:
        header += s.recv(2 - len(header))
    b1, b2 = header[0], header[1]
    opcode = b1 & 0x0F
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack(">H", s.recv(2))[0]
    elif length == 127:
        length = struct.unpack(">Q", s.recv(8))[0]
    payload = b""
    while len(payload) < length:
        payload += s.recv(length - len(payload))
    if opcode == 0x9:  # ping -> respond pong
        s.sendall(b"\x8a\x80" + os.urandom(4))
        return None
    if opcode == 0x1:
        return payload.decode("utf-8", errors="replace")
    return None


def main():
    s = ws_connect()
    print("WS connected")

    # Enqueue a safe command via REST (what the UI buttons do)
    body = json.dumps({"verb": "GUIDE", "target": "UP"}).encode()
    req = urllib.request.Request(
        f"{API}/api/commands", data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        row = json.loads(resp.read())
    print(f"enqueued {row['verb']} {row['short_id']}")

    # Collect WS messages for ~8s
    events = []
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            msg = ws_recv_msg(s, timeout=max(0.5, deadline - time.monotonic()))
        except socket.timeout:
            break
        except Exception as e:
            print(f"recv error: {e}")
            break
        if msg is None:
            continue
        try:
            data = json.loads(msg)
        except json.JSONDecodeError:
            continue
        if data.get("type") == "command":
            c = data.get("command", {})
            events.append((data.get("event"), c.get("short_id"), c.get("status")))
            print(f"WS event: {data.get('event'):10s} {c.get('verb', ''):9s} "
                  f"{c.get('short_id', '')} -> {c.get('status')}"
                  f"{' [DUP]' if data.get('dup') else ''}")
    s.close()

    kinds = [e[0] for e in events]
    ok = "enqueued" in kinds and "sent" in kinds and "acked" in kinds
    print(f"\ncommand events received: {kinds}")
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
