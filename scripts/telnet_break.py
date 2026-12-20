#!/usr/bin/env python3
"""telnet_break.py — test whether IAC IP breaks a running kOS script."""
import socket
import time


def filter_iac(data: bytes) -> bytes:
    filtered = bytearray()
    i = 0
    while i < len(data):
        if data[i] == 0xFF:
            i += 2
            if i < len(data) and data[i - 1] in (0xFB, 0xFC, 0xFD, 0xFE):
                i += 1
        else:
            filtered.append(data[i])
            i += 1
    return bytes(filtered)


def drain(s, timeout=1.0):
    chunks = []
    s.settimeout(timeout)
    try:
        while True:
            d = s.recv(8192)
            if not d:
                break
            chunks.append(d)
    except socket.timeout:
        pass
    return filter_iac(b"".join(chunks)).decode("utf-8", errors="replace")


s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
out = []
try:
    s.connect(("127.0.0.1", 5410))
    time.sleep(1)
    drain(s)
    s.sendall(b"1\r")
    time.sleep(3)
    out.append("=== ATTACH ===")
    out.append(drain(s, timeout=2.0)[:300])

    out.append("=== SEND IAC IP (0xFF 0xF4) ===")
    s.sendall(b"\xff\xf4")
    time.sleep(2)
    out.append(drain(s, timeout=2.0)[:600])

    out.append("=== PRINT ALIVE ===")
    s.sendall(b'PRINT "ALIVE".\r')
    time.sleep(2)
    out.append(drain(s, timeout=2.0)[:600])
finally:
    s.close()

text = "\n".join(out)
with open("scripts/break_test_output.txt", "w", encoding="utf-8") as f:
    f.write(text)
print(text[:1500])
