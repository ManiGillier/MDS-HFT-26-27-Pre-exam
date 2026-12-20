#!/usr/bin/env python3
"""telnet_ip_test.py — decisive test: does IAC IP (255,244) break a running script?

Waits for the attach menu prompt, attaches, confirms telemetry is flowing,
then sends IAC IP and later a PRINT command. Full raw capture throughout.
"""
import socket
import time

HOST, PORT = "127.0.0.1", 5410

s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
raw = bytearray()
events = []


def recv_avail(timeout=0.25):
    s.settimeout(timeout)
    try:
        d = s.recv(4096)
        if d:
            raw.extend(d)
            return d
    except socket.timeout:
        pass
    return b""


try:
    s.connect((HOST, PORT))
    t0 = time.monotonic()

    # Phase 1: wait for menu prompt ">"
    menu = b""
    while b">" not in menu and time.monotonic() - t0 < 10:
        menu += recv_avail(0.5)
    events.append((time.monotonic() - t0, "menu prompt seen"))

    # Phase 2: attach
    time.sleep(0.5)
    s.sendall(b"1\r")
    events.append((time.monotonic() - t0, "SENT attach 1"))

    # Phase 3: wait for telemetry to confirm attach + script running
    t_attach = time.monotonic()
    while time.monotonic() - t_attach < 8:
        recv_avail(0.25)
    events.append((time.monotonic() - t0, "post-attach wait done (telemetry should be in capture)"))

    # Phase 4: send IAC IP
    s.sendall(b"\xff\xf4")
    events.append((time.monotonic() - t0, "SENT IAC IP"))

    # Phase 5: wait 6s, watching for telemetry to stop
    t_ip = time.monotonic()
    while time.monotonic() - t_ip < 6:
        recv_avail(0.25)
    events.append((time.monotonic() - t0, "post-IP wait done"))

    # Phase 6: send PRINT, wait for response
    s.sendall(b'PRINT "ALIVE-AFTER-IP".\r')
    events.append((time.monotonic() - t0, "SENT PRINT"))
    t_print = time.monotonic()
    while time.monotonic() - t_print < 6:
        recv_avail(0.25)
    events.append((time.monotonic() - t0, "post-PRINT wait done"))
except Exception as e:
    events.append((-1, f"ERROR: {e}"))
finally:
    s.close()

with open("scripts/ip_test_raw.bin", "wb") as f:
    f.write(bytes(raw))
with open("scripts/ip_test_events.txt", "w") as f:
    for t, e in events:
        f.write(f"{t:.1f}s: {e}\n")
print(f"captured {len(raw)} bytes")
